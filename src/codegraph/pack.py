"""Pack ranked hits into a small context for a model with a limited window.

Direct hits get their code. Graph neighbors get only their signature and the
relation, because a signature costs few tokens and often is enough.
"""
from .chunker import tokens
from .retrieve import Hit, Retriever

FENCE = {"php": "php", "cpp": "cpp"}
FULL_CODE_MIN = 0.35  # relative score (top hit = 1.0) to get code, not only a signature
LIST_MIN = 0.12  # below this, a hit is noise


def _code_block(c: dict) -> str:
    part = f" (part {c['part']})" if c["part"] else ""
    head = f"### {c['path']}:{c['start_line']}-{c['end_line']}  {c['qname']}{part}"
    if c["kind"] == "file":
        head = f"### {c['path']}:{c['start_line']}-{c['end_line']}  (file level code)"
    return f"{head}\n```{FENCE.get(c['lang'], '')}\n{c['text']}\n```"


def _signature_line(c: dict, relation: str | None) -> str:
    rel = f" — {relation}" if relation else ""
    return f"- {c['path']}:{c['start_line']} `{c['signature'] or c['qname']}`{rel}"


def pack(r: Retriever, hits: list[Hit], max_tokens: int, notes: list[str] | None = None) -> str:
    if not hits:
        return "No results. Try other words, a class or function name, or run: codegraph index"
    data = r.chunks([h.chunk_id for h in hits])
    full, short = [], []
    used = 0
    for h in hits:
        c = data.get(h.chunk_id)
        if c is None:
            continue
        if h.score < LIST_MIN:
            break  # hits are sorted by score
        block = _code_block(c)
        if h.sources != ["graph"] and h.score >= FULL_CODE_MIN \
                and used + tokens(block) <= max_tokens * 0.8:
            full.append(block)
            used += tokens(block)
        else:
            line = _signature_line(c, h.relation)
            if used + tokens(line) > max_tokens:
                break
            short.append(line)
            used += tokens(line)
    out = []
    if notes:
        out += [f"> {n}" for n in notes]
    if full:
        out.append("## Code\n\n" + "\n\n".join(full))
    if short:
        out.append("## Related (call get_symbol for the code)\n" + "\n".join(short))
    return "\n\n".join(out)


def hit_rows(r: Retriever, hits: list[Hit]) -> list[dict]:
    """Compact search results for tools and the CLI."""
    data = r.chunks([h.chunk_id for h in hits])
    rows = []
    for h in hits:
        c = data.get(h.chunk_id)
        if c:
            rows.append({"symbol": c["qname"], "location": f"{c['path']}:{c['start_line']}",
                         "score": round(h.score, 3), "found_by": sorted(set(h.sources)),
                         "relation": h.relation, "signature": c["signature"]})
    return rows
