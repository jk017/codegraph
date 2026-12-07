from dataclasses import dataclass, field

CLASS_KINDS = ("class", "interface", "trait", "enum", "struct", "union")
FUNC_KINDS = ("function", "method")
FILE_KEY = "<file>"


@dataclass
class Symbol:
    key: str  # unique inside one file
    kind: str
    name: str
    qname: str
    container: str | None
    start_line: int
    end_line: int
    signature: str
    start_off: int = 0
    body_open: int = -1  # offset of "{"
    body_close: int = -1  # offset of "}"
    parent_key: str | None = None


@dataclass
class Edge:
    src_key: str
    kind: str  # CONTAINS CALLS INSTANTIATES EXTENDS IMPLEMENTS USES INCLUDES IMPORTS
    dst: str  # target name as well as the parser can qualify it
    hint: str | None = None  # container of the target, if known
    conf: float = 1.0


@dataclass
class ParseResult:
    lang: str
    symbols: list[Symbol] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)


@dataclass
class Chunk:
    symbol_key: str
    kind: str
    start_line: int
    end_line: int
    text: str
    part: str = ""  # "2/3" when a big symbol is split
