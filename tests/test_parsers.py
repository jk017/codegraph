from codegraph.parsers import language_of, parse


def _p(lang, src):
    r = parse(lang, "x", src)
    syms = {s.qname: s for s in r.symbols if s.kind != "file"}
    edges = {(e.src_key.split("@")[0], e.kind, e.dst, e.hint) for e in r.edges}
    return syms, edges


def test_php_namespace_imports_and_typed_calls():
    syms, edges = _p("php", """<?php
namespace App\\X;
use Lib\\{Repo, Clock as C};
class S extends Base implements I {
    use T1, T2;
    public function __construct(private Repo $repo) {}
    public function run(Foo $f): void {
        $this->repo->save();
        $f->go();
        C::now();
        parent::run();
        helper();
    }
}""")
    assert {"App\\X\\S", "App\\X\\S::run", "App\\X\\S::__construct"} <= set(syms)
    assert ("App\\X\\S", "EXTENDS", "App\\X\\Base", None) in edges
    assert ("App\\X\\S", "USES", "App\\X\\T2", None) in edges
    assert ("App\\X\\S::run", "CALLS", "save", "Lib\\Repo") in edges
    assert ("App\\X\\S::run", "CALLS", "go", "App\\X\\Foo") in edges
    assert ("App\\X\\S::run", "CALLS", "now", "Lib\\Clock") in edges
    assert ("App\\X\\S::run", "CALLS", "run", "App\\X\\Base") in edges
    assert ("App\\X\\S::run", "CALLS", "App\\X\\helper", None) in edges


def test_php_function_inside_if_block_and_closures():
    syms, _ = _p("php", "<?php if (!function_exists('f')) { function f() { $g = function () { return 1; }; } }")
    assert list(syms) == ["f"]


def test_php_empty_and_html_only_files():
    assert _p("php", "") == ({}, set())
    assert _p("php", "<html>{</html>")[0] == {}


def test_cpp_classes_methods_and_out_of_line_definitions():
    syms, edges = _p("cpp", """
namespace a { namespace b {
class [[nodiscard]] API Foo final : public Base<int>, private N {
public:
    Foo() : x_(1), y_{2} { init(); }
    bool operator==(const Foo&) const { return true; }
    template <typename T> T get() { return T(); }
};
} }
void a::b::Foo::run() { this->stop(); a::util::log(1); }
static int __attribute__((unused)) helper(int v) { return v; }
auto lam = [](int v) { return v; };
""")
    assert {"a::b::Foo", "a::b::Foo::Foo", "a::b::Foo::operator==", "a::b::Foo::get",
            "a::b::Foo::run", "helper"} == set(syms)
    assert ("a::b::Foo", "EXTENDS", "Base", None) in edges
    assert ("a::b::Foo::run", "MEMBER_OF", "a::b::Foo", None) in edges
    assert ("a::b::Foo::run", "CALLS", "stop", "a::b::Foo") in edges
    assert ("a::b::Foo::run", "CALLS", "log", "a::util") in edges
    assert ("a::b::Foo::Foo", "CALLS", "init", "a::b::Foo") in edges


def test_cpp_unbalanced_preprocessor_branches_do_not_break_later_symbols():
    syms, _ = _p("cpp", """int f(int v) {
#ifdef A
    if (v) {
#else
    if (!v) {
#endif
        return 1;
    }
    return 0;
}
int g() { return 2; }
""")
    assert "f" in syms and "g" in syms


def test_cpp_enum_struct_typedef_are_not_functions():
    syms, _ = _p("cpp", "enum class E : int { A, B };\ntypedef struct { int x; } T;\nstruct P { int y; };")
    assert set(syms) == {"P"}


def test_language_detection():
    text = (".md", ".js")
    assert language_of("a/b.PHP", text) == "php"
    assert language_of("x.hpp", text) == "cpp"
    assert language_of("README.md", text) == "text"
    assert language_of("Makefile", text) is None
    assert language_of("blob.bin", text) is None
