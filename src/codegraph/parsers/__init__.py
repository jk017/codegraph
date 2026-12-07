"""Parser registry. A parser is `parse(path, text) -> ParseResult`.

To add a language (for example with tree-sitter), write a module with a
`parse` function and add its file extensions to LANGUAGES.
"""
from ..models import FILE_KEY, ParseResult, Symbol
from . import cfamily, php

LANGUAGES = {
    "php": (php.parse, (".php", ".phtml", ".inc")),
    "cpp": (cfamily.parse, (".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".ino")),
}
BY_EXT = {ext: lang for lang, (_, exts) in LANGUAGES.items() for ext in exts}


def language_of(path: str, text_exts: tuple[str, ...]) -> str | None:
    ext = "." + path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
    if ext in BY_EXT:
        return BY_EXT[ext]
    return "text" if ext in text_exts else None


def parse(lang: str, path: str, text: str) -> ParseResult:
    if lang in LANGUAGES:
        return LANGUAGES[lang][0](path, text)
    res = ParseResult("text")
    lines = text.count("\n") + 1
    res.symbols.append(Symbol(FILE_KEY, "file", path.rsplit("/", 1)[-1], path, None, 1, lines, path))
    return res
