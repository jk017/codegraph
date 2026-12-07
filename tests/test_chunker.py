from codegraph.chunker import make_chunks, tokens
from codegraph.parsers import parse


def test_big_function_is_split_with_overlap_and_header():
    body = "\n".join(f"    $x{i} = compute_value_number_{i}($a, $b);" for i in range(300))
    src = f"<?php\nfunction big() {{\n{body}\n}}\n"
    chunks = make_chunks(parse("php", "x.php", src), src, 200, 1000, 3)
    parts = [c for c in chunks if c.kind == "function"]
    assert len(parts) > 3
    assert all(tokens(c.text) <= 200 for c in parts)
    assert parts[0].part == f"1/{len(parts)}"
    assert parts[1].start_line <= parts[0].end_line  # windows overlap


def test_class_outline_hides_method_bodies():
    src = "<?php\nclass A {\n  public function f() {\n    secret();\n  }\n}\n"
    chunks = make_chunks(parse("php", "x.php", src), src, 400, 100, 2)
    outline = next(c for c in chunks if c.kind == "class")
    assert "secret" not in outline.text and "function f()" in outline.text
    assert (outline.start_line, outline.end_line) == (2, 6)


def test_text_file_windows_and_empty_file():
    src = "\n".join(f"line {i}" for i in range(250))
    chunks = make_chunks(parse("text", "a.md", src), src, 10_000, 100, 5)
    assert len(chunks) == 3 and chunks[0].start_line == 1
    assert make_chunks(parse("text", "e.md", ""), "", 400, 100, 5) == []
