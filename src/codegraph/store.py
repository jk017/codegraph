"""SQLite storage: files, symbols, edges, chunks, keyword index (FTS5) and vectors."""
import sqlite3
from pathlib import Path

from .models import Chunk, ParseResult
from .textutil import split_ident, terms

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE, lang TEXT, sha1 TEXT, size INTEGER, mtime REAL);
CREATE TABLE IF NOT EXISTS symbols(
  id INTEGER PRIMARY KEY, file_id INTEGER REFERENCES files(id) ON DELETE CASCADE,
  kind TEXT, name TEXT, qname TEXT, container TEXT, start_line INTEGER, end_line INTEGER,
  signature TEXT);
CREATE INDEX IF NOT EXISTS sym_name ON symbols(name COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS sym_qname ON symbols(qname COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS sym_file ON symbols(file_id);
CREATE TABLE IF NOT EXISTS edges(
  id INTEGER PRIMARY KEY, file_id INTEGER REFERENCES files(id) ON DELETE CASCADE,
  src_id INTEGER, kind TEXT, dst_name TEXT, hint TEXT, conf REAL,
  dst_id INTEGER, dst_conf REAL);
CREATE INDEX IF NOT EXISTS edge_src ON edges(src_id);
CREATE INDEX IF NOT EXISTS edge_dst ON edges(dst_id);
CREATE INDEX IF NOT EXISTS edge_name ON edges(dst_name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY, file_id INTEGER REFERENCES files(id) ON DELETE CASCADE,
  symbol_id INTEGER, kind TEXT, start_line INTEGER, end_line INTEGER, part TEXT,
  name TEXT, terms TEXT, text TEXT, vector BLOB);
CREATE INDEX IF NOT EXISTS chunk_symbol ON chunks(symbol_id);
CREATE INDEX IF NOT EXISTS chunk_novec ON chunks(id) WHERE vector IS NULL;
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  name, terms, text, content='chunks', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
  INSERT INTO chunks_fts(rowid, name, terms, text) VALUES (new.id, new.name, new.terms, new.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts, rowid, name, terms, text)
  VALUES ('delete', old.id, old.name, old.terms, old.text);
END;
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=30, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")  # readers work while the indexer writes
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def meta(self, key: str, default: str | None = None) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, str(value)))

    def file_row(self, path: str):
        return self.db.execute("SELECT * FROM files WHERE path=?", (path,)).fetchone()

    def touch(self, path: str, size: int, mtime: float) -> None:
        with self.db:
            self.db.execute("UPDATE files SET size=?, mtime=? WHERE path=?", (size, mtime, path))

    def replace_file(self, path, lang, sha1, size, mtime, res: ParseResult, chunks: list[Chunk]):
        """Write all data of one file in one transaction."""
        with self.db:
            self.db.execute("DELETE FROM files WHERE path=?", (path,))
            fid = self.db.execute("INSERT INTO files(path, lang, sha1, size, mtime) VALUES (?,?,?,?,?)",
                                  (path, lang, sha1, size, mtime)).lastrowid
            ids: dict[str, int] = {}
            for s in res.symbols:
                ids[s.key] = self.db.execute(
                    "INSERT INTO symbols(file_id, kind, name, qname, container, start_line, end_line,"
                    " signature) VALUES (?,?,?,?,?,?,?,?)",
                    (fid, s.kind, s.name, s.qname, s.container, s.start_line, s.end_line,
                     s.signature)).lastrowid
            self.db.executemany(
                "INSERT INTO edges(file_id, src_id, kind, dst_name, hint, conf, dst_id, dst_conf)"
                " VALUES (?,?,?,?,?,?,?,?)",
                [(fid, ids[e.src_key], e.kind, e.dst, e.hint, e.conf,
                  ids.get(e.dst) if e.kind == "CONTAINS" else None,
                  1.0 if e.kind == "CONTAINS" else None) for e in res.edges if e.src_key in ids])
            by_key = {s.key: s for s in res.symbols}
            rows = []
            for c in chunks:
                s = by_key[c.symbol_key]
                name = f"{s.qname} {' '.join(split_ident(s.name))}"
                rows.append((fid, ids[c.symbol_key], c.kind, c.start_line, c.end_line, c.part,
                             name, terms(c.text), c.text))
            self.db.executemany(
                "INSERT INTO chunks(file_id, symbol_id, kind, start_line, end_line, part, name,"
                " terms, text) VALUES (?,?,?,?,?,?,?,?,?)", rows)

    def remove_missing(self, seen: set[str]) -> int:
        gone = [r[0] for r in self.db.execute("SELECT path FROM files") if r[0] not in seen]
        with self.db:
            self.db.executemany("DELETE FROM files WHERE path=?", [(p,) for p in gone])
        return len(gone)

    def reset(self) -> None:
        with self.db:
            for table in ("chunks", "edges", "symbols", "files"):
                self.db.execute(f"DELETE FROM {table}")
            self.db.execute("DELETE FROM meta WHERE key LIKE 'embed_%'")
        self.db.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
        self.db.commit()

    def missing_vectors(self, limit: int):
        return self.db.execute(
            "SELECT c.id, c.text, c.part, s.qname, s.kind, s.signature, f.path FROM chunks c"
            " JOIN symbols s ON s.id=c.symbol_id JOIN files f ON f.id=c.file_id"
            " WHERE c.vector IS NULL LIMIT ?", (limit,)).fetchall()

    def set_vectors(self, rows: list[tuple[bytes, int]]) -> None:
        with self.db:
            self.db.executemany("UPDATE chunks SET vector=? WHERE id=?", rows)

    def bump_generation(self) -> None:
        with self.db:
            self.set_meta("generation", int(self.meta("generation", "0")) + 1)

    def stats(self) -> dict:
        q = lambda sql: self.db.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "files": q("SELECT COUNT(*) FROM files"),
            "symbols": q("SELECT COUNT(*) FROM symbols WHERE kind != 'file'"),
            "edges": q("SELECT COUNT(*) FROM edges"),
            "edges_resolved": q("SELECT COUNT(*) FROM edges WHERE dst_id IS NOT NULL"),
            "chunks": q("SELECT COUNT(*) FROM chunks"),
            "chunks_without_vector": q("SELECT COUNT(*) FROM chunks WHERE vector IS NULL"),
            "embed_model": self.meta("embed_model", "-"),
            "last_index": self.meta("last_index", "never"),
        }
