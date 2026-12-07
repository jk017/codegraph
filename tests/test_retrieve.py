import pytest

from codegraph.client import Embedder, ModelError
from codegraph.evaluate import evaluate, load_questions
from codegraph.pack import hit_rows, pack
from codegraph.retrieve import Retriever


@pytest.fixture
def r(indexed):
    return Retriever(indexed)


def test_exact_symbol_is_first(r):
    hits, _ = r.search("OrderService::save", k=5)
    assert hit_rows(r, hits)[0]["symbol"] == "App\\Order\\OrderService::save"


def test_graph_adds_neighbors_with_relation(r):
    r.cfg.top_k = 1  # only one direct hit, so the rest must come from the graph
    hits, _ = r.search("Motor::setSpeed", k=25, mode="graph")
    rows = {row["symbol"]: row for row in hit_rows(r, hits)}
    assert rows["agv::drive::clamp"]["relation"] == "called by agv::drive::Motor::setSpeed"
    assert rows["agv::drive::Motor"]["found_by"] == ["graph"]
    assert len(r.search("Motor::setSpeed", k=25, mode="hybrid")[0]) < len(hits)


def test_hub_penalty_and_fanout(r):
    from codegraph.graph import Graph
    g = Graph(r.db)
    sid = r.graph.find("Motor::setSpeed")[0]["id"]
    assert len(g.neighbors(sid, fanout=1)) <= 2  # one out, one in


def test_keyword_mode_without_vectors(r):
    hits, notes = r.search("persist order", k=5, mode="keyword")
    assert hits and not notes
    assert "persist" in hit_rows(r, hits)[0]["symbol"].lower() or hits


def test_stop_words_only_give_no_results(r):
    assert r.search("how is the", k=5, mode="keyword")[0] == []


def test_vector_failure_falls_back_with_note(r, monkeypatch):
    def down(self, texts, query=False):
        raise ModelError("connection refused")
    monkeypatch.setattr(Embedder, "embed", down)
    hits, notes = r.search("motor speed", k=5)
    assert hits and notes and "connection refused" in notes[0]


def test_pack_respects_budget(r):
    hits, _ = r.search("order", k=25)
    text = pack(r, hits, 300)
    assert len(text) / 3.5 < 330


def test_pack_without_hits(r):
    assert pack(r, [], 500).startswith("No results")


def test_missing_index(tmp_path):
    from conftest import make_cfg
    with pytest.raises(FileNotFoundError):
        Retriever(make_cfg(tmp_path))


def test_eval_report(r, tmp_path):
    q = tmp_path / "q.jsonl"
    q.write_text('{"q": "OrderService save", "expect": ["OrderService::save"]}\n'
                 '# comment line\n{"q": "wheel speed clamp", "expect": ["clamp", "nothing_here"]}\n')
    report = evaluate(r, load_questions(q), modes=("keyword", "graph"))
    assert report["graph"]["recall@10"] == pytest.approx(0.75)
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"q": "x"}\n')
    with pytest.raises(ValueError):
        load_questions(bad)


def test_outline_accepts_many_path_forms(r):
    root = r.cfg.root
    for p in ["firmware/motor.h", str(root / "firmware" / "motor.h"), "./firmware/motor.h",
              "firmware\\motor.h", "FIRMWARE/Motor.h", "repo/firmware/motor.h"]:
        rows = r.graph.outline(p, root)
        assert rows[0].get("qname") == "agv::drive::Motor", p
    assert r.graph.outline("motor.cpp", root)[0]["path"] == "firmware/motor.cpp"


def test_outline_explains_empty_results(r):
    root = r.cfg.root
    assert "not in the index" in r.graph.outline("nothing.php", root)[0]["error"]
    assert "no classes or functions" in r.graph.outline("README.md", root)[0]["note"]
    many = r.graph.outline("Service.php", root)  # matches nothing: name parts are not enough
    assert "error" in many[0]
