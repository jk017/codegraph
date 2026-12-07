import os
import threading

import pytest

from codegraph import indexer
from codegraph.client import Embedder, ModelError
from codegraph.indexer import IndexBusy, ModelChanged, index_lock, run_index
from codegraph.store import Store

from conftest import make_cfg

QUIET = {"log": lambda m: None}


def _paths(cfg):
    s = Store(cfg.db_path)
    try:
        return {r[0] for r in s.db.execute("SELECT path FROM files")}
    finally:
        s.close()


def test_first_run_indexes_and_skips_junk(indexed):
    paths = _paths(indexed)
    assert "src/Order/OrderService.php" in paths and "firmware/motor.cpp" in paths
    assert not any(p.startswith("vendor/") or p.endswith((".bin", ".min.js")) for p in paths)
    assert "legacy/helpers.php" in paths  # cp1252 file


def test_second_run_is_incremental(indexed):
    stats = run_index(indexed, **QUIET)
    assert stats["parsed"] == 0 and stats["unchanged"] > 0 and stats.get("embedded", 0) == 0


def test_change_delete_and_rename(indexed, repo):
    f = repo / "firmware" / "bus.c"
    f.write_text(f.read_text() + "\nint bus_close(void) { return 0; }\n")
    os.rename(repo / "legacy" / "report.php", repo / "legacy" / "report_v2.php")
    (repo / "src" / "Order" / "BaseService.php").unlink()
    stats = run_index(indexed, **QUIET)
    assert stats["parsed"] == 2 and stats["removed"] == 2
    paths = _paths(indexed)
    assert "legacy/report_v2.php" in paths and "src/Order/BaseService.php" not in paths
    s = Store(indexed.db_path)
    assert s.db.execute("SELECT COUNT(*) FROM symbols WHERE name='bus_close'").fetchone()[0] == 1
    # The edge OrderService -> BaseService lost its target; resolve must clear it.
    row = s.db.execute("SELECT dst_id FROM edges WHERE kind='EXTENDS'"
                       " AND dst_name='App\\Order\\BaseService'").fetchone()
    assert row[0] is None
    # No orphan rows in the keyword index.
    assert s.db.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == \
        s.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    s.close()


def test_touch_without_change_does_not_parse(indexed, repo):
    f = repo / "firmware" / "bus.c"
    os.utime(f, (1, 1))
    assert run_index(indexed, **QUIET)["parsed"] == 0


def test_too_big_file_is_skipped_and_removed(indexed, repo):
    (repo / "firmware" / "bus.c").write_text("int x;\n" * 300_000)
    stats = run_index(indexed, **QUIET)
    assert stats["skipped"] >= 1 and "firmware/bus.c" not in _paths(indexed)


def test_empty_repo(tmp_path):
    cfg = make_cfg(tmp_path)
    stats = run_index(cfg, **QUIET)
    assert stats["parsed"] == 0


def test_lock_blocks_a_second_run(indexed):
    with index_lock(indexed):
        result = {}
        t = threading.Thread(target=lambda: result.setdefault("e", _try(indexed)))
        t.start()
        t.join()
        assert isinstance(result["e"], IndexBusy)


def _try(cfg):
    try:
        with index_lock(cfg):
            return None
    except IndexBusy as exc:
        return exc


def test_model_change_needs_rebuild(indexed, repo):
    cfg = make_cfg(repo, "ollama", 'base_url = "http://x"\nmodel = "other"')
    with pytest.raises(ModelChanged):
        run_index(cfg, **QUIET)
    cfg = make_cfg(repo)
    assert run_index(cfg, rebuild=True, **QUIET)["parsed"] > 0


def test_embedding_failure_leaves_pending_and_next_run_continues(repo, monkeypatch):
    cfg = make_cfg(repo)
    real = Embedder.embed
    calls = {"n": 0}

    def flaky(self, texts, query=False):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ModelError("server down")
        return real(self, texts, query)

    monkeypatch.setattr(Embedder, "embed", flaky)
    cfg.embedding.batch_size = 5
    stats = run_index(cfg, **QUIET)
    assert stats["embedded"] == 5 and stats["pending"] > 0
    stats = run_index(cfg, **QUIET)
    assert stats["parsed"] == 0 and stats["pending"] == 0 and stats["embedded"] > 0


def test_provider_none_then_add_vectors_without_reparse(repo):
    cfg = make_cfg(repo, "none")
    run_index(cfg, **QUIET)
    cfg = make_cfg(repo, "hash")
    stats = run_index(cfg, **QUIET)
    assert stats["parsed"] == 0 and stats["embedded"] > 0 and stats["pending"] == 0


def test_decode_variants():
    assert indexer.decode("﻿a\r\nb".encode()) == "a\nb"
    assert indexer.decode("K\xf6ln".encode("cp1252")) == "Köln"


def test_calls_are_not_linked_across_languages(indexed):
    s = Store(indexed.db_path)
    row = s.db.execute(
        "SELECT e.dst_id FROM edges e JOIN symbols s ON s.id=e.src_id"
        " WHERE s.qname='agv::drive::Motor::setSpeed' AND e.dst_name='log'").fetchone()
    s.close()
    assert row[0] is None  # BaseService::log is PHP, the caller is C++
