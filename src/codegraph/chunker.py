"""Turn parsed symbols into chunks that fit the embedding model.

- function / method: its source; split into windows if too long
- class: an outline, with method bodies replaced by "{ … }"
- file: the lines that no top-level symbol covers (globals, macros, scripts)
- text files: line windows
"""
from .models import CLASS_KINDS, FILE_KEY, FUNC_KINDS, Chunk, ParseResult

CHARS_PER_TOKEN = 3.5  # code has more tokens per char than prose


def tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN) + 1


def _windows(lines: list[str], first: int, lim) -> list[tuple[int, int]]:
    """(start, end) 1-based line ranges inside the token and line limits."""
    max_tokens, max_lines, overlap = lim
    out, i, n = [], 0, len(lines)
    while i < n:
        j, size = i, 0
        while j < n and (j == i or (size + tokens(lines[j]) <= max_tokens and j - i < max_lines)):
            size += tokens(lines[j])
            j += 1
        out.append((first + i, first + j - 1))
        if j >= n:
            break
        i = max(j - overlap, i + 1)
    return out


def _split(key, kind, lines, first, lim) -> list[Chunk]:
    text = "\n".join(lines)
    if tokens(text) <= lim[0] and len(lines) <= lim[1]:
        return [Chunk(key, kind, first, first + len(lines) - 1, text)] if text.strip() else []
    wins = _windows(lines, first, lim)
    return [Chunk(key, kind, s, e, "\n".join(lines[s - first:e - first + 1]), f"{k}/{len(wins)}")
            for k, (s, e) in enumerate(wins, 1)
            if any(x.strip() for x in lines[s - first:e - first + 1])]


def _outline(text: str, cls, children) -> str:
    parts, pos = [], cls.start_off
    for c in children:
        if c.body_open < pos or c.body_close > cls.body_close:
            continue
        parts.append(text[pos:c.body_open + 1])
        parts.append(" … ")
        pos = c.body_close
    parts.append(text[pos:cls.body_close + 1])
    return "".join(parts)


def make_chunks(res: ParseResult, text: str, max_tokens: int, max_lines: int,
                overlap: int) -> list[Chunk]:
    lim = (max_tokens, max_lines, overlap)
    src = text.split("\n")
    chunks: list[Chunk] = []
    covered = [False] * (len(src) + 1)
    syms = [s for s in res.symbols if s.kind != "file"]
    for s in syms:
        if s.kind in FUNC_KINDS:
            chunks += _split(s.key, s.kind, src[s.start_line - 1:s.end_line], s.start_line, lim)
        elif s.kind in CLASS_KINDS:
            kids = sorted((c for c in syms if c.parent_key == s.key and c.kind in FUNC_KINDS),
                          key=lambda c: c.body_open)
            parts = _split(s.key, s.kind, _outline(text, s, kids).split("\n"), s.start_line, lim)
            if len(parts) == 1:  # the outline is shorter than the class; show the real range
                parts[0].end_line = s.end_line
            chunks += parts
        if s.parent_key is None:
            covered[s.start_line:s.end_line + 1] = [True] * (s.end_line - s.start_line + 1)
    run: list[int] = []
    for ln in range(1, len(src) + 2):  # one extra step closes the last run
        if ln <= len(src) and not covered[ln]:
            run.append(ln)
            continue
        lines = [src[i - 1] for i in run]
        if run and (not syms or sum(1 for x in lines if x.strip()) >= 3):
            chunks += _split(FILE_KEY, "file", lines, run[0], lim)
        run = []
    return chunks
