import re

from ..lexer import Lines, mask_c
from ..models import FILE_KEY, Edge, ParseResult, Symbol
from .scopes import Block, dedupe, signature, start_line, walk

NS = re.compile(r"\bnamespace\s*([\w:]*)\s*$")
EXTERN = re.compile(r'\bextern\s*"[^"]*"\s*$')
ENUM = re.compile(r"\benum\b[^(]*$")
CLASS = re.compile(
    r"\b(class|struct|union)\s+(?:(?:\w+|\[\[.*?\]\])\s+)*?(?!final\b)(\w+)\s*"
    r"(?:final\s*)?(?::(?!:)\s*([^{;]*))?$", re.S)
NAME_BEFORE = re.compile(
    r"((?:[A-Za-z_]\w*(?:<[^<>()]*>)?\s*::\s*)*"
    r"(?:operator\s*(?:\(\)|[^\s(]+)|~?[A-Za-z_]\w*))(?:<[^<>()]*>)?\s*$")
INIT_COLON = re.compile(r"(?<!:):(?!:)")
INCLUDE = re.compile(r'(?m)^[ \t]*#[ \t]*include[ \t]*[<"]([^>"\n]+)[>"]')
CALL = re.compile(
    r"\bthis\s*->\s*(?P<this>~?\w+)\s*\("
    r"|(?:\.|->)\s*(?P<member>~?\w+)\s*\("
    r"|\bnew\s+(?P<new>(?:\w+\s*::\s*)*\w+)"
    r"|(?<![\w.>~])(?P<qual>(?:\w+\s*::\s*)+)(?P<qm>~?\w+)\s*(?:<[^<>;()]*>)?\s*\("
    r"|(?<![\w.>~])(?P<fn>[A-Za-z_]\w*)\s*(?:<[^<>;()]*>)?\s*\("
)
NOT_CALLS = {"if", "for", "while", "switch", "return", "sizeof", "catch", "static_cast",
             "dynamic_cast", "const_cast", "reinterpret_cast", "decltype", "alignof", "alignas",
             "typeid", "defined", "throw", "case", "do", "else", "new", "delete", "noexcept",
             "__attribute__", "__declspec", "static_assert", "operator"}


def _paren_groups(h: str) -> list[tuple[int, int]]:
    """Top-level (...) groups that are not inside template <...>."""
    out, depth, angle, start = [], 0, 0, 0
    for i, c in enumerate(h):
        if c == "(":
            start = i if depth == 0 else start
            depth += 1
        elif c == ")" and depth:
            depth -= 1
            if depth == 0 and angle == 0:
                out.append((start, i))
        elif depth == 0 and c == "<":
            if h[i - 1:i] != "<" and h[i + 1:i + 2] not in ("<", "=") \
                    and not h[:i].rstrip().endswith("operator"):
                angle += 1
        elif depth == 0 and c == ">" and angle and h[i - 1:i] != "-":
            angle -= 1
    return out


def _no_templates(s: str) -> str:
    for _ in range(3):
        s = re.sub(r"<[^<>]*>", "", s)
    return s


def _func(header: str):
    for s, e in _paren_groups(header):
        m = NAME_BEFORE.search(header, 0, s)
        if not m:
            continue
        qual = re.sub(r"\s+", "", re.sub(r"<[^<>()]*>", "", m.group(1)))
        name = qual.split("::")[-1]
        if name in NOT_CALLS:  # e.g. __attribute__((x)) before the real name
            continue
        if "=" in _no_templates(header[:m.start()]):  # lambda or initializer
            return None
        return {"qual": qual, "name": name, "init": bool(INIT_COLON.search(header[e + 1:]))}
    return None


def _bases(s: str | None) -> list[str]:
    parts, depth, cur = [], 0, ""
    for c in s or "":
        depth += (c == "<") - (c == ">")
        if c == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += c
    parts.append(cur)
    out = []
    for p in parts:
        p = re.sub(r"\b(public|protected|private|virtual)\b", "", re.sub(r"<.*", "", p, flags=re.S))
        if p.strip():
            out.append(re.sub(r"\s+", "", p))
    return out


def classify(header: str):
    if m := NS.search(header):
        return "ns", {"name": m.group(1)}
    if EXTERN.search(header):
        return "ns", {"name": ""}
    if ENUM.search(header):
        return "other", {}
    if m := CLASS.search(header):
        return "class", {"kind": m.group(1), "name": m.group(2), "bases": _bases(m.group(3))}
    if f := _func(header):
        # "Foo() : a(1), b{2} {": the first "{" belongs to the init list, not to the body.
        if f["init"] and re.search(r"[\w>]\s*$", header):
            return "skip", {}
        return "func", f
    return "other", {}


def _prefix(block: Block) -> str:
    names, b = [], block.parent
    while b is not None:
        if b.info.get("name"):
            names.append(b.info["name"])
        b = b.parent
    return "::".join(reversed(names))


def _join(*parts: str) -> str:
    return "::".join(p for p in parts if p)


def parse(path: str, text: str) -> ParseResult:
    masked = mask_c(text)
    blocks = walk(masked, classify)
    lines, src = Lines(text), text.split("\n")
    res = ParseResult("cpp")
    res.symbols.append(Symbol(FILE_KEY, "file", path.rsplit("/", 1)[-1], path, None, 1, len(src), path))
    for inc in INCLUDE.findall(text):
        res.edges.append(Edge(FILE_KEY, "INCLUDES", inc.strip().lstrip("./"), conf=0.8))

    classes: dict[int, Symbol] = {}
    for b in blocks:
        if b.kind not in ("class", "func"):
            continue
        line, off = start_line(src, masked, lines, b)
        end, sig = lines.line(b.close), signature(masked, b)
        prefix = _prefix(b)
        if b.kind == "class":
            qname = _join(prefix, b.info["name"])
            outer = classes.get(b.parent.open) if b.parent is not None else None
            sym = Symbol(f"{qname}@{line}", b.info["kind"], b.info["name"], qname,
                         outer.qname if outer else None, line, end, sig, off, b.open, b.close,
                         parent_key=outer.key if outer else None)
            classes[b.open] = sym
            for base in b.info["bases"]:
                res.edges.append(Edge(sym.key, "EXTENDS", base, conf=0.9))
            res.edges.append(Edge(sym.parent_key or FILE_KEY, "CONTAINS", sym.key))
            res.symbols.append(sym)
            continue
        owner = classes.get(b.parent.open) if b.parent is not None and b.parent.kind == "class" else None
        qual, name = b.info["qual"], b.info["name"]
        if owner:
            container = owner.qname
        elif "::" in qual:
            container = _join(prefix, qual.rsplit("::", 1)[0])
        else:
            container = None
        qname = _join(container, name) if container else _join(prefix, name)
        sym = Symbol(f"{qname}@{line}", "method" if container else "function", name, qname,
                     container, line, end, sig, off, b.open, b.close,
                     parent_key=owner.key if owner else None)
        res.edges.append(Edge(sym.parent_key or FILE_KEY, "CONTAINS", sym.key))
        if container and not owner:  # out-of-line definition: link it to its class
            res.edges.append(Edge(sym.key, "MEMBER_OF", container, conf=0.9))
        res.edges.extend(_calls(sym, masked[b.open + 1:b.close]))
        res.symbols.append(sym)
    res.edges = dedupe(res.edges)
    return res


def _calls(sym: Symbol, body: str) -> list[Edge]:
    cls, out = sym.container, []
    for m in CALL.finditer(body):
        g = m.groupdict()
        if g["this"]:
            out.append(Edge(sym.key, "CALLS", g["this"], cls, 0.9))
        elif g["member"]:
            out.append(Edge(sym.key, "CALLS", g["member"], None, 0.3))
        elif g["new"]:
            out.append(Edge(sym.key, "INSTANTIATES", re.sub(r"\s+", "", g["new"]), conf=0.9))
        elif g["qual"]:
            hint = re.sub(r"\s+", "", g["qual"]).rstrip(":")
            out.append(Edge(sym.key, "CALLS", g["qm"], hint, 0.8))
        elif g["fn"] and g["fn"] not in NOT_CALLS:
            out.append(Edge(sym.key, "CALLS", g["fn"], cls, 0.6))
    return out
