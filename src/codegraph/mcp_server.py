"""MCP server (stdio). OpenCode, IDEs and agents call these tools."""
from pathlib import Path

try:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as Server
except ImportError:  # mcp 2.x renamed FastMCP to MCPServer
    from mcp.server.mcpserver import MCPServer as Server

from .config import Config
from .indexer import decode, run_index
from .models import CLASS_KINDS
from .pack import hit_rows, pack
from .retrieve import Retriever
from .store import Store

INSTRUCTIONS = """Search tools for this code base (PHP, C, C++).
Start with get_context: it gives ranked code plus related symbols in a small token budget.
Use get_symbol for the full code of one symbol, get_callers / get_callees to follow the
call graph, and file_outline to see the structure of one file."""


def build(cfg: Config) -> Server:
    server = Server("codegraph", instructions=INSTRUCTIONS)
    state: dict = {}

    def retriever() -> Retriever:
        if "r" not in state:
            state["r"] = Retriever(cfg)
        return state["r"]

    @server.tool()
    def get_context(query: str, max_tokens: int = 0) -> str:
        """Best first call. Returns the most relevant code for a question, plus related
        symbols from the call/inheritance graph, packed into max_tokens (default from config)."""
        r = retriever()
        hits, notes = r.search(query, k=25, mode="graph")
        return pack(r, hits, max_tokens or cfg.context_tokens, notes)

    @server.tool()
    def search_code(query: str, limit: int = 10) -> list[dict]:
        """Ranked list of matching symbols with location and signature, without code."""
        r = retriever()
        hits, _ = r.search(query, k=max(1, min(limit, 50)), mode="graph")
        return hit_rows(r, hits)

    @server.tool()
    def get_symbol(name: str) -> str:
        """Full source of a function or method, or the outline of a class.
        Accepts Class::method, Namespace\\Class, or a short name."""
        r = retriever()
        rows = r.graph.find(name, limit=3)
        if not rows:
            return f"No symbol '{name}'. Use search_code to find the name."
        out = []
        for s in rows:
            out.append(f"### {s['path']}:{s['start_line']}-{s['end_line']}  {s['qname']} ({s['kind']})")
            out.append(_source(r, cfg, s))
        return "\n".join(out)

    @server.tool()
    def get_callers(name: str, depth: int = 1) -> list[dict]:
        """Functions and methods that call (or instantiate) the symbol, up to depth 3."""
        return retriever().graph.related(name, "in", max(1, min(depth, 3)))

    @server.tool()
    def get_callees(name: str, depth: int = 1) -> list[dict]:
        """Functions and methods that the symbol calls (or instantiates), up to depth 3."""
        return retriever().graph.related(name, "out", max(1, min(depth, 3)))

    @server.tool()
    def file_outline(path: str) -> list[dict]:
        """Classes, functions and methods of one file, with line numbers.
        The path can be absolute, relative to the repo root, or only the file name."""
        return retriever().graph.outline(path, cfg.root)

    @server.tool()
    def index_status() -> dict:
        """Size and age of the index."""
        store = Store(cfg.db_path)
        try:
            return store.stats()
        finally:
            store.close()

    @server.tool()
    def reindex() -> dict:
        """Update the index for changed files. Usually fast; the first run can take long."""
        stats = run_index(cfg, log=lambda _msg: None)
        state.pop("r", None)
        return stats

    return server


def _source(r: Retriever, cfg: Config, s) -> str:
    if s["kind"] in CLASS_KINDS:  # classes can be very long: give the outline
        row = r.db.execute("SELECT text FROM chunks WHERE symbol_id=? ORDER BY id",
                           (s["id"],)).fetchall()
        return "\n".join(x[0] for x in row)
    path = Path(cfg.root) / s["path"]
    try:
        lines = decode(path.read_bytes()).splitlines()
        body = lines[s["start_line"] - 1:s["end_line"]]
        cut = f"\n… ({len(body) - 400} more lines)" if len(body) > 400 else ""
        return "\n".join(body[:400]) + cut
    except OSError:  # file deleted after the last index run
        rows = r.db.execute("SELECT text FROM chunks WHERE symbol_id=? ORDER BY id", (s["id"],))
        return "\n".join(x[0] for x in rows)
