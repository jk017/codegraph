import re

from ..lexer import Lines, mask_php
from ..models import FILE_KEY, Edge, ParseResult, Symbol
from .scopes import Block, dedupe, signature, start_line, walk

NS_BLOCK = re.compile(r"\bnamespace\s*([\w\\]*)\s*$")
NS_STMT = re.compile(r"namespace\s+([\w\\]+)")
USE_STMT = re.compile(r"use\s+(?:function\s+|const\s+)?([\w\\]+)(?:\s*\{([^}]*)\}|\s+as\s+(\w+))?\s*$", re.S)
CLASS = re.compile(
    r"\b(class|interface|trait|enum)\s+(\w+)(?:\s*:\s*\w+)?"
    r"(?:\s+extends\s+([\w\\,\s]+?))?(?:\s+implements\s+([\w\\,\s]+?))?\s*$"
)
FUNC = re.compile(r"\bfunction\s+&?\s*(\w+)\s*\((.*)\)\s*(?::\s*[?\w\\|&()\s]+)?\s*$", re.S)
GROUP_USE = re.compile(r"(?:^|;|\s)use\s+(?:function\s+|const\s+)?[\w\\]+\\\s*$")
TRAIT_USE = re.compile(r"(?:^|\s)use\s+([\w\\,\s]+)$")
PARAM = re.compile(r"([?\\\w|]+)\s+&?(?:\.\.\.)?\$(\w+)")
PROP = re.compile(r"\b(?:public|protected|private|var)(?:\s+(?:static|readonly))*\s+([?\\\w|]+)\s+\$(\w+)")
NEW_VAR = re.compile(r"\$(\w+)\s*=\s*new\s+([\\\w]+)")
INCLUDE = re.compile(r"\b(?:require|include)(?:_once)?\b[\s(]*(?:__DIR__\s*\.\s*)?['\"]([^'\"]+\.\w+)['\"]")
CALL = re.compile(
    r"\$this\s*->\s*(?P<this>\w+)\s*\("
    r"|\$this\s*->\s*(?P<prop>\w+)\s*->\s*(?P<pm>\w+)\s*\("
    r"|\b(?P<scope>self|static|parent)\s*::\s*(?P<sm>\w+)\s*\("
    r"|(?<![\w$\\])(?P<cls>\\?[A-Za-z_][\w\\]*)\s*::\s*(?P<cm>\w+)\s*\("
    r"|\$(?P<var>\w+)\s*->\s*(?P<vm>\w+)\s*\("
    r"|\bnew\s+(?P<new>\\?[A-Za-z_][\w\\]*)"
    r"|(?<![\w$>:\\])(?P<fn>\\?[A-Za-z_][\w\\]*)\s*\("
)
SCALARS = {"int", "float", "string", "bool", "array", "mixed", "callable", "iterable", "object",
           "void", "null", "false", "true", "never", "self", "static"}
NOT_CALLS = {"if", "elseif", "while", "for", "foreach", "switch", "catch", "match", "function", "fn",
             "array", "list", "isset", "empty", "unset", "echo", "print", "return", "exit", "die",
             "include", "require", "include_once", "require_once", "eval", "new", "and", "or", "use"}


def _names(s: str | None) -> list[str]:
    return [n.strip() for n in (s or "").split(",") if n.strip()]


def _type(t: str) -> str | None:
    t = t.lstrip("?").split("|")[0]
    return None if t.lower() in SCALARS else t


class _Ctx:
    def __init__(self):
        self.ns_events: list[tuple[int, str]] = []
        self.imports: dict[str, str] = {}
        self.traits: dict[int, list[str]] = {}  # class block offset -> names

    def on_statement(self, header: str, owner: Block | None, pos: int):
        h = header.strip()
        if owner is not None and owner.kind == "class":
            if m := TRAIT_USE.search(h):
                self.traits.setdefault(owner.open, []).extend(_names(m.group(1)))
            return
        if m := NS_STMT.fullmatch(h):
            self.ns_events.append((pos, m.group(1)))
        elif m := USE_STMT.fullmatch(h):
            base, group, alias = m.groups()
            if group is not None:
                for part in _names(group):
                    name, _, al = part.partition(" as ")
                    full = base.rstrip("\\") + "\\" + name.strip()
                    self.imports[(al.strip() or name.strip().split("\\")[-1]).lower()] = full
            else:
                self.imports[(alias or base.split("\\")[-1]).lower()] = base.lstrip("\\")

    def namespace(self, block: Block) -> str:
        b = block.parent
        while b is not None:
            if b.kind == "ns":
                return b.info["name"]
            b = b.parent
        ns = ""
        for pos, name in self.ns_events:
            if pos > block.open:
                break
            ns = name
        return ns

    def resolve(self, name: str, ns: str, cls: str | None) -> str:
        if name.startswith("\\"):
            return name[1:]
        if name.lower() in ("self", "static") and cls:
            return cls
        head, _, rest = name.partition("\\")
        if head.lower() in self.imports:
            return self.imports[head.lower()] + ("\\" + rest if rest else "")
        return f"{ns}\\{name}" if ns else name


def classify(header: str):
    if GROUP_USE.search(header):  # "use A\{B, C};" is a statement, not a block
        return "skip", {}
    if m := NS_BLOCK.search(header):
        return "ns", {"name": m.group(1)}
    if m := CLASS.search(header):
        return "class", {"kind": m.group(1), "name": m.group(2),
                         "extends": _names(m.group(3)), "implements": _names(m.group(4))}
    if m := FUNC.search(header):
        return "func", {"name": m.group(1), "params": m.group(2)}
    return "other", {}


def parse(path: str, text: str) -> ParseResult:
    masked = mask_php(text)
    ctx = _Ctx()
    blocks = walk(masked, classify, ctx.on_statement)
    lines, src = Lines(text), text.split("\n")
    res = ParseResult("php")
    res.symbols.append(Symbol(FILE_KEY, "file", path.rsplit("/", 1)[-1], path, None, 1, len(src), path))
    for inc in INCLUDE.findall(text):
        res.edges.append(Edge(FILE_KEY, "INCLUDES", inc.lstrip("./"), conf=0.8))
    for full in ctx.imports.values():
        res.edges.append(Edge(FILE_KEY, "IMPORTS", full, conf=0.9))

    keys: dict[int, Symbol] = {}
    for b in blocks:
        if b.kind not in ("class", "func"):
            continue
        ns = ctx.namespace(b)
        owner = keys.get(b.parent.open) if b.parent is not None and b.parent.kind == "class" else None
        line, off = start_line(src, masked, lines, b)
        name = b.info["name"]
        if b.kind == "class":
            qname = f"{ns}\\{name}" if ns else name
            sym = Symbol(f"{qname}@{line}", b.info["kind"], name, qname, None, line,
                         lines.line(b.close), signature(masked, b), off, b.open, b.close)
            for parent in b.info["extends"]:
                res.edges.append(Edge(sym.key, "EXTENDS", ctx.resolve(parent, ns, qname), conf=0.9))
            for iface in b.info["implements"]:
                res.edges.append(Edge(sym.key, "IMPLEMENTS", ctx.resolve(iface, ns, qname), conf=0.9))
            for trait in ctx.traits.get(b.open, []):
                res.edges.append(Edge(sym.key, "USES", ctx.resolve(trait, ns, qname), conf=0.9))
        else:
            cls = owner.qname if owner else None
            qname = f"{cls}::{name}" if cls else (f"{ns}\\{name}" if ns else name)
            sym = Symbol(f"{qname}@{line}", "method" if owner else "function", name, qname, cls,
                         line, lines.line(b.close), signature(masked, b), off, b.open, b.close,
                         parent_key=owner.key if owner else None)
            res.edges.extend(_calls(sym, b, masked, ctx, ns, owner))
        res.edges.append(Edge(sym.parent_key or FILE_KEY, "CONTAINS", sym.key))
        keys[b.open] = sym
        res.symbols.append(sym)
    res.edges = dedupe(res.edges)
    return res


def _calls(sym: Symbol, b: Block, masked: str, ctx: _Ctx, ns: str, owner: Symbol | None):
    cls = owner.qname if owner else None
    parent_cls = None
    props: dict[str, str] = {}
    if owner is not None:
        cblock = b.parent
        ext = cblock.info.get("extends") or []
        parent_cls = ctx.resolve(ext[0], ns, cls) if ext else None
        props = {v: t for t, v in PROP.findall(masked[cblock.open:cblock.close])}
    vars_ = {v: t for t, v in PARAM.findall(b.info["params"])}
    body = masked[b.open + 1:b.close]
    vars_.update({v: t for v, t in NEW_VAR.findall(body)})

    def typed(t):
        t = t and _type(t)
        return ctx.resolve(t, ns, cls) if t else None

    out = []
    for m in CALL.finditer(body):
        g = m.groupdict()
        if g["this"]:
            out.append(Edge(sym.key, "CALLS", g["this"], cls, 0.9))
        elif g["prop"]:
            hint = typed(props.get(g["prop"]))
            out.append(Edge(sym.key, "CALLS", g["pm"], hint, 0.8 if hint else 0.3))
        elif g["scope"]:
            hint = parent_cls if g["scope"] == "parent" else cls
            out.append(Edge(sym.key, "CALLS", g["sm"], hint, 0.9))
        elif g["cls"]:
            out.append(Edge(sym.key, "CALLS", g["cm"], ctx.resolve(g["cls"], ns, cls), 0.8))
        elif g["var"]:
            hint = typed(vars_.get(g["var"]))
            out.append(Edge(sym.key, "CALLS", g["vm"], hint, 0.7 if hint else 0.3))
        elif g["new"]:
            if g["new"].lower() not in ("class", "static", "self"):
                out.append(Edge(sym.key, "INSTANTIATES", ctx.resolve(g["new"], ns, cls), conf=0.9))
        elif g["fn"] and g["fn"].lower() not in NOT_CALLS:
            out.append(Edge(sym.key, "CALLS", ctx.resolve(g["fn"], ns, None), None, 0.6))
    return out
