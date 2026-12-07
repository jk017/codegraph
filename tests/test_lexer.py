from codegraph.lexer import Lines, mask_c, mask_php


def test_mask_keeps_length_and_newlines():
    src = 'a = "x{\n" /* { */ // }\nb'
    out = mask_c(src)
    assert len(out) == len(src) and out.count("\n") == src.count("\n")
    assert "{" not in out and "}" not in out


def test_c_char_literal_raw_string_and_digit_separator():
    src = "char c = '{'; auto s = R\"x(a { b)x\"; int n = 1'000'000; wchar_t w = L'}';"
    out = mask_c(src)
    assert "{" not in out and "}" not in out
    assert "1'000'000" in out  # separators are code, not char literals


def test_c_preprocessor_lines_are_masked():
    out = mask_c("#define F(x) { x }\nint a;\n#if X \\\n  { \n")
    assert "{" not in out and "int a;" in out


def test_php_html_heredoc_and_comments():
    src = """<html>{ js }</html>
<?php
$a = <<<SQL
  {
  SQL;
# comment {
$b = '}'; // }
?>
<p>}</p>"""
    out = mask_php(src)
    assert "{" not in out and "}" not in out
    assert "$a =" in out and "$b =" in out


def test_php_attribute_is_not_a_comment():
    out = mask_php("<?php\n#[Route('/x')]\nfunction f() {}")
    assert "#[Route(" in out and "function f() {}" in out


def test_lines_mapping():
    lines = Lines("a\nbb\nccc")
    assert lines.line(0) == 1 and lines.line(2) == 2 and lines.line(5) == 3
    assert lines.offset(3) == 5


def test_c_keeps_first_branch_or_else_of_if_zero():
    out = mask_c("#if A\nkeep1 {\n#else\ndrop1 {\n#endif\n#if 0\ndrop2\n#else\nkeep2\n#endif\n")
    assert "keep1" in out and "keep2" in out and "drop1" not in out and "drop2" not in out
    nested = mask_c("#if 0\n#if B\nx1\n#else\nx2\n#endif\n#endif\ny")
    assert "x1" not in nested and "x2" not in nested and "y" in nested
