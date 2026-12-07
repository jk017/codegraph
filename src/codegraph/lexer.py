"""Mask strings and comments so that brace matching is safe.

The masked text has the same length and the same newlines as the source.
Masked characters become spaces, so all offsets and line numbers stay valid.
"""
import re
from bisect import bisect_right


def blank(s: str) -> str:
    return re.sub(r"[^\n]", " ", s)


def _lit(s: str) -> str:
    """Keep the delimiters of a literal, blank the content (also of unterminated ones)."""
    if len(s) >= 2 and s[-1] in "\"'`":
        return s[0] + blank(s[1:-1]) + s[-1]
    return s[:1] + blank(s[1:])


_C_TOKEN = re.compile(r'(?m)^[ \t]*#|//|/\*|\b(?:u8|[uUL])?R"|"|\'')
_C_STR = re.compile(r'"(?:[^"\\\n]|\\.)*"?')
_C_CHR = re.compile(r"'(?:[^'\\\n]|\\.)*'?")
_RAW_DELIM = re.compile(r'([^ ()\\\t\n]{0,16})\(')


def _eol(text: str, i: int, continuation: bool) -> int:
    while True:
        nl = text.find("\n", i)
        if nl == -1:
            return len(text)
        if continuation and nl > 0 and text[nl - 1] == "\\":
            i = nl + 1
            continue
        return nl


def _is_digit_separator(text: str, i: int) -> bool:
    """C++14 digit separator: 1'000'000. A char literal never follows a number."""
    j = i - 1
    while j >= 0 and (text[j].isalnum() or text[j] in "_'"):
        j -= 1
    return i > 0 and text[j + 1].isdigit()


def mask_c(text: str) -> str:
    """C / C++: comments, strings, char and raw literals, preprocessor lines."""
    out, i = [], 0
    while (m := _C_TOKEN.search(text, i)):
        start, tok = m.start(), m.group()
        out.append(text[i:start])
        if tok.lstrip().startswith("#"):
            end = _eol(text, start, continuation=True)
            out.append(blank(text[start:end]))
        elif tok == "//":
            end = _eol(text, start, continuation=True)
            out.append(blank(text[start:end]))
        elif tok == "/*":
            end = text.find("*/", m.end())
            end = len(text) if end == -1 else end + 2
            out.append(blank(text[start:end]))
        elif tok.endswith('R"'):
            d = _RAW_DELIM.match(text, m.end())
            if d:
                close = text.find(")" + d.group(1) + '"', d.end())
                end = len(text) if close == -1 else close + len(d.group(1)) + 2
            else:
                end = _C_STR.match(text, m.end() - 1).end()
            out.append(_lit(text[start:end]))
        elif tok == "'" and _is_digit_separator(text, start):
            end = m.end()
            out.append(tok)
        else:
            end = (_C_STR if tok == '"' else _C_CHR).match(text, start).end()
            out.append(_lit(text[start:end]))
        i = end
    out.append(text[i:])
    return _mask_inactive_branches(text, "".join(out))


_PP = re.compile(r"[ \t]*#[ \t]*(if|ifdef|ifndef|elif|else|endif)\b(.*)")


def _mask_inactive_branches(text: str, masked: str) -> str:
    """Keep one branch of each #if: the first, or the #else of "#if 0".

    Two branches often open the same brace twice, which breaks brace matching.
    """
    src, out = text.split("\n"), masked.split("\n")
    stack: list[list[bool]] = []  # [skipping, a branch was taken]
    for n, line in enumerate(src):
        m = _PP.match(line)
        parent = bool(stack) and stack[-1][0]
        if m and m.group(1).startswith("if"):
            zero = m.group(1) == "if" and m.group(2).split("//")[0].strip() == "0"
            stack.append([True, True] if parent else [zero, not zero])
        elif m and m.group(1) in ("elif", "else") and stack:
            outer = len(stack) > 1 and stack[-2][0]
            top = stack[-1]
            top[0] = outer or top[1]
            top[1] = top[1] or not top[0]
        elif m and m.group(1) == "endif" and stack:
            stack.pop()
        elif stack and stack[-1][0]:
            out[n] = blank(out[n])
    return "\n".join(out)


_PHP_OPEN = re.compile(r"<\?(?:php\b|=)?", re.I)
_PHP_TOKEN = re.compile(r"\?>|//|#(?!\[)|/\*|<<<|[\"'`]")
_HEREDOC = re.compile(r"<<<[ \t]*([\"']?)([A-Za-z_]\w*)\1[ \t]*\n")
_PHP_STR = {
    "'": re.compile(r"'(?:[^'\\]|\\.)*'?", re.S),
    '"': re.compile(r'"(?:[^"\\]|\\.)*"?', re.S),
    "`": re.compile(r"`(?:[^`\\]|\\.)*`?", re.S),
}


def mask_php(text: str) -> str:
    """PHP: inline HTML outside <?php ?>, comments, strings, heredoc, nowdoc."""
    out, i, n = [], 0, len(text)
    while i < n:
        o = _PHP_OPEN.search(text, i)
        if not o:
            out.append(blank(text[i:]))
            break
        out.append(blank(text[i:o.end()]))
        i = o.end()
        while (m := _PHP_TOKEN.search(text, i)):
            start, tok = m.start(), m.group()
            out.append(text[i:start])
            if tok == "?>":
                out.append("; ")  # a close tag ends a statement
                i = m.end()
                break
            if tok in ("//", "#"):
                end = _eol(text, start, continuation=False)
                close = text.find("?>", start, end)
                end = close if close != -1 else end
                out.append(blank(text[start:end]))
            elif tok == "/*":
                end = text.find("*/", m.end())
                end = n if end == -1 else end + 2
                out.append(blank(text[start:end]))
            elif tok == "<<<":
                h = _HEREDOC.match(text, start)
                if not h:
                    out.append(tok)
                    i = m.end()
                    continue
                close = re.compile(rf"(?m)^[ \t]*{h.group(2)}\b").search(text, h.end())
                end = close.end() if close else n
                out.append(_lit(text[start:end]))
            else:
                end = _PHP_STR[tok].match(text, start).end()
                out.append(_lit(text[start:end]))
            i = end
        else:
            out.append(text[i:])
            i = n
    return "".join(out)


class Lines:
    """Map character offsets to 1-based line numbers."""

    def __init__(self, text: str):
        self.starts = [0] + [m.end() for m in re.finditer("\n", text)]

    def line(self, offset: int) -> int:
        return bisect_right(self.starts, offset)

    def offset(self, line: int) -> int:
        return self.starts[line - 1]
