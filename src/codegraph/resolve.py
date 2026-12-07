"""Link edge targets (names) to symbol ids, across all files.

This runs after each index run, because a changed file can add or remove
targets of edges in files that did not change.
"""
import re
from collections import defaultdict

from .models import CLASS_KINDS, FUNC_KINDS

SEP = re.compile(r"::|\\")
TYPE_EDGES = ("EXTENDS", "IMPLEMENTS", "USES", "IMPORTS", "INSTANTIATES", "MEMBER_OF")


def _ends(qname: str, suffix: str) -> bool:
    return qname == suffix or qname.endswith("::" + suffix) or qname.endswith("\\" + suffix)


class _Index:
    def __init__(self, db):
        self.by_q, self.by_name = defaultdict(list), defaultdict(list)
        self.files = defaultdict(list)
        self.qname = {}
        self.lang: dict[int, str] = {}
        for r in db.execute("SELECT s.id, s.kind, s.name, s.qname, f.lang FROM symbols s"
                            " JOIN files f ON f.id = s.file_id"):
            self.lang[r["id"]] = r["lang"]
            if r["kind"] == "file":
                self.files[r["qname"].rsplit("/", 1)[-1].lower()].append((r["qname"].lower(), r["id"]))
                continue
            q = r["qname"].lower()
            self.qname[r["id"]] = q
            self.by_q[q].append(r)
            self.by_name[r["name"].lower()].append(r)
        self.parents: dict[int, list[int]] = defaultdict(list)

    def _same(self, rows, lang: str, kinds) -> list:
        """A PHP call never targets C++ code: keep candidates of the same language."""
        return [r for r in rows if r["kind"] in kinds and r["lang"] == lang]

    def type_id(self, name: str, lang: str):
        n = name.lower().lstrip("\\")
        last = SEP.split(n)[-1]
        if exact := self._same(self.by_q.get(n, []), lang, CLASS_KINDS):
            return exact[0]["id"], 1.0
        named = self._same(self.by_name.get(last, []), lang, CLASS_KINDS)
        suffix = [r for r in named if _ends(r["qname"].lower(), n)]
        if len(suffix) == 1:
            return suffix[0]["id"], 0.9
        return (named[0]["id"], 0.6) if len(named) == 1 else (None, None)

    def member(self, name: str, cls_id: int, depth: int = 0):
        cls = self.qname.get(cls_id)
        for r in self.by_name.get(name, []):
            if r["kind"] in FUNC_KINDS and cls and self.qname[r["id"]] == f"{cls}::{name}":
                return r["id"]
        if depth < 3:
            for parent in self.parents.get(cls_id, []):
                if (found := self.member(name, parent, depth + 1)) is not None:
                    return found
        return None

    def call_id(self, dst: str, hint: str | None, conf: float, lang: str):
        n = dst.lower().lstrip("\\")
        last = SEP.split(n)[-1]
        funcs = self._same(self.by_name.get(last, []), lang, FUNC_KINDS)
        if hint:
            h = hint.lower().lstrip("\\")
            hit = [r for r in funcs if _ends(r["qname"].lower(), f"{h}::{last}")]
            if hit:
                return hit[0]["id"], conf
            cls_id, cls_conf = self.type_id(hint, lang)
            if cls_id is not None and (found := self.member(last, cls_id)) is not None:
                return found, conf * cls_conf * 0.9  # inherited method
            conf *= 0.6  # the hint was wrong, for example a free function
        if exact := self._same(self.by_q.get(n, []), lang, FUNC_KINDS):
            return exact[0]["id"], conf
        return (funcs[0]["id"], conf * 0.7) if len(funcs) == 1 else (None, None)

    def file_id(self, dst: str):
        d = dst.lower().replace("\\", "/")
        hits = [fid for path, fid in self.files.get(d.rsplit("/", 1)[-1], [])
                if path == d or path.endswith("/" + d)]
        return (hits[0], 0.8 if len(hits) == 1 else 0.4) if hits else (None, None)


def resolve_edges(db) -> int:
    idx = _Index(db)
    edges = db.execute("SELECT id, src_id, kind, dst_name, hint, conf FROM edges"
                       " WHERE kind != 'CONTAINS'").fetchall()
    result: dict[int, tuple] = {}
    for e in edges:
        if e["kind"] in TYPE_EDGES:
            result[e["id"]] = idx.type_id(e["dst_name"], idx.lang[e["src_id"]])
            if e["kind"] == "EXTENDS" and result[e["id"]][0] is not None:
                idx.parents[e["src_id"]].append(result[e["id"]][0])
        elif e["kind"] == "INCLUDES":
            result[e["id"]] = idx.file_id(e["dst_name"])
    for e in edges:
        if e["kind"] == "CALLS":
            result[e["id"]] = idx.call_id(e["dst_name"], e["hint"], e["conf"], idx.lang[e["src_id"]])
    with db:
        db.executemany("UPDATE edges SET dst_id=?, dst_conf=? WHERE id=?",
                       [(d, c, e_id) for e_id, (d, c) in result.items()])
    return sum(1 for d, _ in result.values() if d is not None)
