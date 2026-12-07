"""Measure retrieval quality on your own questions.

questions.jsonl, one object for each line:
  {"q": "where is the wheel speed limited?", "expect": ["clamp", "Motor::setSpeed"]}
An expected item matches if it is part of a result's symbol name or location.
"""
import json
from pathlib import Path

from .pack import hit_rows
from .retrieve import MODES, Retriever


def load_questions(path: Path) -> list[dict]:
    out = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip() and not line.lstrip().startswith("#"):
            item = json.loads(line)
            if not item.get("q") or not item.get("expect"):
                raise ValueError(f"Line {n}: need 'q' and a non-empty 'expect' list")
            out.append(item)
    return out


def _ranks(rows: list[dict], expect: list[str]) -> list[int | None]:
    """1-based rank of the first result that matches each expected item."""
    ranks = []
    for e in expect:
        e = e.lower()
        ranks.append(next((i for i, r in enumerate(rows, 1)
                           if e in r["symbol"].lower() or e in r["location"].lower()), None))
    return ranks


def evaluate(r: Retriever, questions: list[dict], modes=MODES, k: int = 10) -> dict:
    report = {}
    for mode in modes:
        r5 = r10 = mrr = 0.0
        misses = []
        for item in questions:
            hits, _ = r.search(item["q"], k=k, mode=mode)
            ranks = _ranks(hit_rows(r, hits), item["expect"])
            found = [x for x in ranks if x is not None]
            r5 += sum(x <= 5 for x in found) / len(ranks)
            r10 += len(found) / len(ranks)
            mrr += 1 / min(found) if found else 0
            if not found:
                misses.append(item["q"])
        n = len(questions) or 1
        report[mode] = {"recall@5": round(r5 / n, 3), "recall@10": round(r10 / n, 3),
                        "mrr": round(mrr / n, 3), "missed": misses}
    return report


def table(report: dict) -> str:
    lines = [f"{'mode':<9} {'recall@5':>9} {'recall@10':>10} {'MRR':>6}  missed"]
    for mode, m in report.items():
        lines.append(f"{mode:<9} {m['recall@5']:>9.3f} {m['recall@10']:>10.3f} {m['mrr']:>6.3f}"
                     f"  {len(m['missed'])}")
    return "\n".join(lines)
