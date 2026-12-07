"""Incremental index: parse changed files, resolve edges, embed chunks without vectors."""
import fnmatch
import hashlib
import os
import time
from contextlib import contextmanager
from datetime import datetime

import numpy as np

from .chunker import make_chunks
from .client import Embedder, ModelError
from .config import Config
from .parsers import language_of, parse
from .resolve import resolve_edges
from .store import Store


class IndexBusy(RuntimeError):
    pass


class ModelChanged(RuntimeError):
    pass


@contextmanager
def index_lock(cfg: Config):
    """OS file lock: the OS releases it when the process stops, so it cannot go stale."""
    cfg.index_dir.mkdir(parents=True, exist_ok=True)
    fh = open(cfg.index_dir / "index.lock", "a+")
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        raise IndexBusy("Another index run is active. Try again later.") from None
    try:
        yield
    finally:
        fh.close()  # closing the handle releases the lock


def walk_repo(cfg: Config):
    """Yield (relative posix path, absolute path). Symlinks are not followed."""
    excluded = {d.lower() for d in cfg.exclude_dirs}
    for dirpath, dirnames, filenames in os.walk(cfg.root):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in excluded
                             and not os.path.islink(os.path.join(dirpath, d)))
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, cfg.root).replace(os.sep, "/")
            if not any(fnmatch.fnmatch(name, g) for g in cfg.exclude_globs) \
                    and not os.path.islink(full):
                yield rel, full


def decode(data: bytes) -> str:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")  # legacy Western European files
    return text.replace("\r\n", "\n").replace("\r", "\n")


def embed_text(row) -> str:
    """The header gives the embedding model the location and the role of the code."""
    head = f"// file: {row['path']}\n"
    if row["kind"] != "file":
        head += f"// {row['kind']}: {row['qname']}\n"
    if row["part"]:
        head += f"// part {row['part']} of: {row['signature']}\n"
    return head + row["text"]


def embed_missing(store: Store, embedder: Embedder, batch: int, log) -> tuple[int, int]:
    done = 0
    while rows := store.missing_vectors(batch):
        try:
            vectors = embedder.embed([embed_text(r) for r in rows])
        except ModelError as exc:
            log(f"Embedding stopped: {exc}. The next run continues.")
            break
        if store.meta("embed_dim") is None:
            store.set_meta("embed_dim", vectors.shape[1])
        elif int(store.meta("embed_dim")) != vectors.shape[1]:
            raise ModelChanged("The vector size changed. Run: codegraph index --rebuild")
        store.set_vectors([(v.tobytes(), r["id"]) for v, r in zip(vectors, rows)])
        done += len(rows)
        log(f"embedded {done} chunks")
    pending = store.db.execute("SELECT COUNT(*) FROM chunks WHERE vector IS NULL").fetchone()[0]
    return done, pending


def run_index(cfg: Config, rebuild: bool = False, log=print) -> dict:
    embedder = Embedder(cfg.embedding)
    with index_lock(cfg):
        store = Store(cfg.db_path)
        try:
            if rebuild:
                store.reset()
            old = store.meta("embed_model")
            has_vectors = store.db.execute(
                "SELECT 1 FROM chunks WHERE vector IS NOT NULL LIMIT 1").fetchone()
            if embedder.enabled:
                if has_vectors and old != embedder.model_id:
                    raise ModelChanged(f"Index has vectors from '{old}', config has "
                                       f"'{embedder.model_id}'. Run: codegraph index --rebuild")
                store.set_meta("embed_model", embedder.model_id)
            stats = {"parsed": 0, "unchanged": 0, "skipped": 0, "removed": 0}
            seen: set[str] = set()
            start = time.time()
            for rel, full in walk_repo(cfg):
                lang = language_of(rel, cfg.text_extensions)
                st = os.stat(full)
                if lang is None or st.st_size > cfg.max_file_bytes:
                    stats["skipped"] += lang is not None
                    continue
                row = store.file_row(rel)
                if row and row["size"] == st.st_size and row["mtime"] == st.st_mtime:
                    seen.add(rel)
                    stats["unchanged"] += 1
                    continue
                data = open(full, "rb").read()
                if b"\0" in data[:8192]:  # binary file
                    stats["skipped"] += 1
                    continue
                seen.add(rel)
                sha1 = hashlib.sha1(data).hexdigest()
                if row and row["sha1"] == sha1:
                    store.touch(rel, st.st_size, st.st_mtime)
                    stats["unchanged"] += 1
                    continue
                text = decode(data)
                res = parse(lang, rel, text)
                chunks = make_chunks(res, text, cfg.chunk_tokens, cfg.chunk_lines, cfg.chunk_overlap)
                store.replace_file(rel, lang, sha1, st.st_size, st.st_mtime, res, chunks)
                stats["parsed"] += 1
                if stats["parsed"] % 500 == 0:
                    log(f"parsed {stats['parsed']} files")
            stats["removed"] = store.remove_missing(seen)
            stats["edges_resolved"] = resolve_edges(store.db)
            if embedder.enabled:
                stats["embedded"], stats["pending"] = embed_missing(
                    store, embedder, cfg.embedding.batch_size, log)
            store.set_meta("last_index", datetime.now().isoformat(timespec="seconds"))
            store.bump_generation()
            stats["seconds"] = round(time.time() - start, 1)
            return stats
        finally:
            store.close()


def vector_matrix(store: Store) -> tuple[np.ndarray, np.ndarray]:
    rows = store.db.execute("SELECT id, vector FROM chunks WHERE vector IS NOT NULL").fetchall()
    if not rows:
        return np.zeros(0, dtype=np.int64), np.zeros((0, 1), dtype=np.float32)
    ids = np.fromiter((r[0] for r in rows), dtype=np.int64, count=len(rows))
    return ids, np.stack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
