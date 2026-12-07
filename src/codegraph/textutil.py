import re

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
CODE_IDENT = re.compile(r"[\\A-Za-z_][\w\\]*(?:(?:::|->|\.)~?[A-Za-z_]\w*)+|[A-Za-z_]\w*")
_PART = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
STOP = {"the", "a", "an", "is", "are", "was", "how", "where", "what", "which", "who", "why", "when",
        "does", "do", "did", "in", "on", "of", "to", "for", "and", "or", "with", "this", "that",
        "it", "be", "by", "from", "can", "i", "we", "you", "code", "find", "show", "me", "there"}


def split_ident(word: str) -> list[str]:
    """OrderService_saveAll -> [order, service, save, all]"""
    return [p.lower() for p in _PART.findall(word)]


def terms(text: str) -> str:
    """Parts of camelCase identifiers, for the keyword index (FTS5 splits '_' itself)."""
    out = set()
    for ident in set(IDENT.findall(text)):
        if any(c.isupper() for c in ident[1:]):
            out.update(split_ident(ident))
    return " ".join(sorted(out))


def looks_like_code(token: str) -> bool:
    """True for OrderService, save_order, Foo::bar, $x->y - not for plain words."""
    return bool(re.search(r"::|->|\\|_|[a-z][A-Z]|^[A-Z][a-z]+[A-Z]", token))


def query_words(query: str) -> list[str]:
    words: list[str] = []
    for ident in IDENT.findall(query):
        for w in [ident.lower(), *split_ident(ident)]:
            if w not in STOP and len(w) > 1 and w not in words:
                words.append(w)
    return words[:32]
