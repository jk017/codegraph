"""Hybrid retrieval: vector + keyword + symbol match, fused with RRF, expanded on the graph."""
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from .client import Embedder, ModelError
from .config import Config
from .graph import Graph
from .indexer import vector_matrix
from .store import Store
from .textutil import CODE_IDENT, looks_like_code, query_words

MODES = ("vector", "keyword", "hybrid", "graph")


@dataclass
class Hit:
    chunk_id: int
    symbol_id: int
    score: float
    sources: list[str] = field(default_factory=list)
    relation: str | None = None  # for graph neighbors: "called by OrderService::save"


class Retriever:
    def __init__(self, cfg: Config):
        if not cfg.db_path.exists():
            raise FileNotFoundError(f"No index at {cfg.db_path}. Run: codegraph index")
        self.cfg = cfg
        self.store = Store(cfg.db_path)
        self.db = self.store.db
        self.embedder = Embedder(cfg.embedding)
        self.graph = Graph(self.db)
        self._gen, self._ids, self._mat = None, None, None

    # --- channels -------------------------------------------------------------
    def vector(self, query: str, k: int) -> list[tuple[int, float]]:
        if not self.embedder.enabled or self.store.meta("embed_model") != self.embedder.model_id:
            return []
        if self._ids is None:
            self._ids, self._mat = vector_matrix(self.store)
        if len(self._ids) == 0:
            return []
        q = self.embedder.embed([query], query=True)[0]
        scores = self._mat @ q
        top = np.argpartition(-scores, min(k, len(scores) - 1))[:k]
        top = top[np.argsort(-scores[top])]
        return [(int(self._ids[i]), float(scores[i])) for i in top]

    def keyword(self, query: str, k: int) -> list[tuple[int, float]]:
        words = query_words(query)
        if not words:
            return []
        match = " OR ".join(f'"{w}"' for w in words)
        rows = self.db.execute(
            "SELECT rowid, bm25(chunks_fts, 8.0, 3.0, 1.0) FROM chunks_fts"
            " WHERE chunks_fts MATCH ? ORDER BY 2 LIMIT ?", (match, k))
        return [(r[0], -r[1]) for r in rows]

    def symbols(self, query: str, k: int) -> tuple[list[tuple[int, float]], float]:
        """Chunks of symbols that the query names. Returns (hits, channel weight)."""
        tokens = [t for t in CODE_IDENT.findall(query) if len(t) > 2]
        strong = any(looks_like_code(t) for t in tokens)
        hits, seen = [], set()
        for t in tokens:
            for s in self.graph.find(t):
                row = self.db.execute("SELECT MIN(id) FROM chunks WHERE symbol_id=?",
                                      (s["id"],)).fetchone()
                if row[0] is not None and row[0] not in seen:
                    seen.add(row[0])
                    hits.append((row[0], 1.0))
        return hits[:k], 2.0 if strong else 0.7

    # --- fusion -------------------------------------------------------------------
    def search(self, query: str, k: int = 10, mode: str = "graph") -> tuple[list[Hit], list[str]]:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        gen = self.store.meta("generation")
        if gen != self._gen:  # the index changed: drop the cached vectors and degrees
            self._gen, self._ids, self.graph = gen, None, Graph(self.db)
        notes, lists = [], {}
        if mode in ("vector", "hybrid", "graph"):
            try:
                lists["vector"] = (self.vector(query, self.cfg.top_k), 1.0)
            except ModelError as exc:
                notes.append(f"Vector search is off for this query: {exc}")
        if mode in ("keyword", "hybrid", "graph"):
            lists["keyword"] = (self.keyword(query, self.cfg.top_k), 1.0)
            lists["symbol"] = self.symbols(query, self.cfg.top_k)
        score: dict[int, float] = defaultdict(float)
        sources: dict[int, list[str]] = defaultdict(list)
        for name, (ranked, weight) in lists.items():
            for rank, (cid, _) in enumerate(ranked, 1):
                score[cid] += weight / (self.cfg.rrf_k + rank)
                sources[cid].append(name)
        if not score:
            return [], notes
        top = max(score.values())
        sym_of = self._symbols_of(list(score))
        hits = {cid: Hit(cid, sym_of[cid], s / top, sources[cid]) for cid, s in score.items()}
        if mode == "graph":
            self._expand(hits)
        ranked = sorted(hits.values(), key=lambda h: -h.score)
        return ranked[:k], notes

    def _expand(self, hits: dict[int, Hit]) -> None:
        seeds: dict[int, float] = {}
        for h in sorted(hits.values(), key=lambda h: -h.score)[:self.cfg.graph_seeds]:
            seeds[h.symbol_id] = max(seeds.get(h.symbol_id, 0.0), h.score)
        gscore, rel = self.graph.expand(seeds, self.cfg.graph_hops, self.cfg.graph_fanout)
        by_symbol = defaultdict(list)
        for h in hits.values():
            by_symbol[h.symbol_id].append(h)
        names = self._qnames({src for _, src in rel.values()})
        for sid, g in gscore.items():
            if sid in by_symbol:  # graph agreement: a hit that is linked to other hits
                for h in by_symbol[sid]:
                    h.score += 0.3 * g
                    h.sources.append("graph")
                continue
            row = self.db.execute("SELECT MIN(id) FROM chunks WHERE symbol_id=?", (sid,)).fetchone()
            if row[0] is None:
                continue
            relation, src = rel[sid]
            hits[row[0]] = Hit(row[0], sid, 0.6 * g, ["graph"], f"{relation} {names.get(src, '?')}")

    def _symbols_of(self, chunk_ids: list[int]) -> dict[int, int]:
        out = {}
        for i in range(0, len(chunk_ids), 500):
            part = chunk_ids[i:i + 500]
            out.update(self.db.execute(
                f"SELECT id, symbol_id FROM chunks WHERE id IN ({','.join('?' * len(part))})", part))
        return out

    def _qnames(self, ids) -> dict[int, str]:
        ids = list(ids)
        if not ids:
            return {}
        rows = self.db.execute(
            f"SELECT id, qname FROM symbols WHERE id IN ({','.join('?' * len(ids))})", ids)
        return {r[0]: r[1] for r in rows}

    def chunks(self, chunk_ids: list[int]) -> dict[int, dict]:
        if not chunk_ids:
            return {}
        rows = self.db.execute(
            "SELECT c.id, c.text, c.start_line, c.end_line, c.part, c.kind, s.qname, s.signature,"
            " f.path, f.lang FROM chunks c JOIN symbols s ON s.id=c.symbol_id"
            f" JOIN files f ON f.id=c.file_id WHERE c.id IN ({','.join('?' * len(chunk_ids))})",
            chunk_ids)
        return {r["id"]: dict(r) for r in rows}
