"""Graph queries: neighbors, expansion from search hits, callers and callees."""
import math
from collections import defaultdict

# Weight of an edge for expansion. "out" = seed -> neighbor, "in" = neighbor -> seed.
WEIGHTS = {
    "CALLS": (0.6, 0.5), "CONTAINS": (0.25, 0.4), "MEMBER_OF": (0.4, 0.25),
    "EXTENDS": (0.5, 0.3), "IMPLEMENTS": (0.4, 0.3), "USES": (0.4, 0.2),
    "INSTANTIATES": (0.4, 0.3), "INCLUDES": (0.15, 0.1), "IMPORTS": (0.15, 0.1),
}
# How the neighbor relates to the seed, for the context text.
LABELS = {
    "CALLS": ("called by", "calls"), "CONTAINS": ("member of", "contains"),
    "MEMBER_OF": ("class of", "member of"), "EXTENDS": ("parent of", "subclass of"),
    "IMPLEMENTS": ("interface of", "implements"), "USES": ("trait used by", "uses"),
    "INSTANTIATES": ("created by", "creates"), "INCLUDES": ("included by", "includes"),
    "IMPORTS": ("imported by", "imports"),
}


class Graph:
    def __init__(self, db):
        self.db = db
        self._degree: dict[int, int] = {}

    def degree(self, sid: int) -> int:
        if sid not in self._degree:
            self._degree[sid] = self.db.execute(
                "SELECT (SELECT COUNT(*) FROM edges WHERE src_id=?)"
                " + (SELECT COUNT(*) FROM edges WHERE dst_id=?)", (sid, sid)).fetchone()[0]
        return self._degree[sid]

    def neighbors(self, sid: int, fanout: int):
        """(neighbor id, edge kind, direction index 0=out 1=in, confidence)."""
        out = self.db.execute(
            "SELECT e.dst_id, e.kind, e.dst_conf FROM edges e JOIN symbols s ON s.id=e.dst_id"
            " WHERE e.src_id=? AND s.kind != 'file' ORDER BY e.dst_conf DESC LIMIT ?", (sid, fanout))
        inc = self.db.execute(
            "SELECT e.src_id, e.kind, e.dst_conf FROM edges e JOIN symbols s ON s.id=e.src_id"
            " WHERE e.dst_id=? AND s.kind != 'file' ORDER BY e.dst_conf DESC LIMIT ?", (sid, fanout))
        return [(r[0], r[1], 0, r[2]) for r in out] + [(r[0], r[1], 1, r[2]) for r in inc]

    def expand(self, seeds: dict[int, float], hops: int, fanout: int):
        """Spread seed scores along edges. Hubs get less, nodes reached twice get more."""
        score: dict[int, float] = defaultdict(float)
        label: dict[int, tuple[float, str, int]] = {}
        frontier = dict(seeds)
        for _ in range(hops):
            nxt: dict[int, float] = {}
            for sid, base in frontier.items():
                for nid, kind, d, conf in self.neighbors(sid, fanout):
                    w = WEIGHTS.get(kind, (0.1, 0.1))[d] * (conf or 0.5) * base
                    w /= math.log2(2 + self.degree(nid))
                    if w < 0.01:
                        continue
                    score[nid] += w
                    nxt[nid] = max(nxt.get(nid, 0.0), w)
                    if nid not in label or label[nid][0] < w:
                        label[nid] = (w, LABELS.get(kind, ("related to",) * 2)[d], sid)
            frontier = dict(sorted(nxt.items(), key=lambda x: -x[1])[:fanout * 3])
        return score, {n: (rel, src) for n, (_, rel, src) in label.items()}

    def find(self, name: str, limit: int = 5):
        """Symbols by qualified name, then by short name."""
        clean = name.strip().lstrip("\\$").removesuffix("()").replace("->", "::")
        rows = self.db.execute(
            "SELECT s.*, f.path FROM symbols s JOIN files f ON f.id=s.file_id"
            " WHERE s.qname=? COLLATE NOCASE AND s.kind != 'file' LIMIT ?", (clean, limit)).fetchall()
        if rows:
            return rows
        short = clean.replace("\\", "::").split("::")[-1]
        rows = self.db.execute(
            "SELECT s.*, f.path FROM symbols s JOIN files f ON f.id=s.file_id"
            " WHERE s.name=? COLLATE NOCASE AND s.kind != 'file'", (short,)).fetchall()
        tail = clean.lower().replace("\\", "::")
        exact = [r for r in rows if r["qname"].lower().replace("\\", "::").endswith(tail)]
        return (exact or rows)[:limit]

    def outline(self, path: str, root) -> list[dict]:
        """Symbols of one file. Accepts an absolute path, a repo-relative path or a file name."""
        p = path.strip().replace("\\", "/")
        base = str(root).replace("\\", "/").rstrip("/") + "/"
        if p.lower().startswith(base.lower()):
            p = p[len(base):]
        p = p.removeprefix("./").strip("/").lower()
        files = self.db.execute("SELECT id, path, lang FROM files").fetchall()
        hits = [f for f in files if f["path"].lower() == p] or [
            f for f in files
            if ("/" + f["path"].lower()).endswith("/" + p) or ("/" + p).endswith("/" + f["path"].lower())]
        if not hits:
            return [{"error": f"'{path}' is not in the index. It can be excluded, bigger than "
                              "max_file_bytes, or new since the last index run (call reindex)."}]
        if len(hits) > 1:
            return [{"error": f"{len(hits)} files match '{path}'. Give more of the path.",
                     "matches": [f["path"] for f in hits[:10]]}]
        rows = self.db.execute(
            "SELECT kind, qname, start_line, end_line, signature FROM symbols"
            " WHERE file_id=? AND kind != 'file' ORDER BY start_line", (hits[0]["id"],)).fetchall()
        if not rows:
            return [{"note": f"'{hits[0]['path']}' is indexed as {hits[0]['lang']}, but it has no "
                             "classes or functions. Use search_code for its content."}]
        return [{"path": hits[0]["path"], **dict(r)} for r in rows]

    def related(self, name: str, direction: str, depth: int = 1, kinds=("CALLS", "INSTANTIATES")):
        """Callers (direction='in') or callees ('out') up to `depth` levels."""
        start = [r["id"] for r in self.find(name)]
        seen, out, frontier = set(start), [], start
        a, b = ("dst_id", "src_id") if direction == "in" else ("src_id", "dst_id")
        marks = ",".join("?" * len(kinds))
        for level in range(1, depth + 1):
            nxt = []
            for sid in frontier:
                for r in self.db.execute(
                        f"SELECT s.qname, s.kind, s.start_line, s.signature, f.path, e.dst_conf, s.id"
                        f" FROM edges e JOIN symbols s ON s.id=e.{b} JOIN files f ON f.id=s.file_id"
                        f" WHERE e.{a}=? AND e.kind IN ({marks}) ORDER BY e.dst_conf DESC LIMIT 50",
                        (sid, *kinds)):
                    if r["id"] not in seen:
                        seen.add(r["id"])
                        nxt.append(r["id"])
                        out.append({"symbol": r["qname"], "kind": r["kind"], "depth": level,
                                    "location": f"{r['path']}:{r['start_line']}",
                                    "confidence": round(r["dst_conf"] or 0, 2)})
            frontier = nxt
        return out
