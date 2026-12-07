"""Walk the braces of masked code and classify each block.

A language gives a `classify(header)` function. The header is the
masked text from the last statement boundary to the "{".
"""
import re
from dataclasses import dataclass

from ..lexer import Lines

CODE = ("func", "skip")  # inside these blocks, no declarations are classified


@dataclass
class Block:
    kind: str  # ns | class | func | other | skip
    info: dict
    header_start: int
    open: int
    close: int = -1
    parent: "Block | None" = None  # nearest enclosing ns or class block


def walk(masked: str, classify, on_statement=None) -> list[Block]:
    blocks: list[Block] = []
    stack: list[Block] = []
    code_depth = 0
    stmt_start = 0
    for m in re.finditer(r"[{};]", masked):
        ch, pos = m.group(), m.start()
        if ch == "{":
            kind, info = ("other", {}) if code_depth else classify(masked[stmt_start:pos])
            parent = next((b for b in reversed(stack) if b.kind in ("ns", "class")), None)
            block = Block(kind, info, stmt_start, pos, parent=parent)
            stack.append(block)
            code_depth += kind in CODE
            if kind != "skip":
                stmt_start = pos + 1
        elif ch == "}":
            if not stack:  # unbalanced, e.g. braces split by #if branches
                stmt_start = pos + 1
                continue
            block = stack.pop()
            block.close = pos
            code_depth -= block.kind in CODE
            if block.kind in ("ns", "class", "func"):
                blocks.append(block)
            if block.kind != "skip" and not code_depth:
                stmt_start = pos + 1
        elif not code_depth:
            if on_statement:
                owner = next((b for b in reversed(stack) if b.kind in ("ns", "class")), None)
                on_statement(masked[stmt_start:pos], owner, pos)
            stmt_start = pos + 1
    for block in reversed(stack):  # unclosed blocks end at the end of the file
        block.close = len(masked) - 1
        if block.kind in ("ns", "class", "func"):
            blocks.append(block)
    blocks.sort(key=lambda b: b.open)
    return blocks


_ACCESS = re.compile(r"(?:\s*(?:public|protected|private|signals|slots)\s*:(?!:))+")
_COMMENT_LINE = re.compile(r"\s*(//|/\*|\*|#\[|///)")


def start_line(src: list[str], masked: str, lines: Lines, block: Block) -> tuple[int, int]:
    """First line of a declaration, with its docblock. Returns (line, offset)."""
    region = masked[block.header_start:block.open]
    access = _ACCESS.match(region)
    off = block.header_start + (access.end() if access else 0)
    off += len(region[off - block.header_start:]) - len(region[off - block.header_start:].lstrip())
    decl_line = line = lines.line(off)
    while line > 1 and _COMMENT_LINE.match(src[line - 2]):
        line -= 1
    return line, (lines.offset(line) if line < decl_line else off)


def signature(masked: str, block: Block, limit: int = 240) -> str:
    sig = " ".join(masked[block.header_start:block.open].split())
    sig = re.sub(r"^(?:(?:public|protected|private)\s*:\s*)+", "", sig)
    return sig[:limit]


def dedupe(edges):
    seen, out = set(), []
    for e in edges:
        k = (e.src_key, e.kind, e.dst.lower(), (e.hint or "").lower())
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out
