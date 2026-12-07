"""codegraph command line."""
import argparse
import json
import sys
from pathlib import Path

from . import config
from .client import ModelError, chat
from .evaluate import evaluate, load_questions, table
from .indexer import IndexBusy, ModelChanged, run_index
from .pack import hit_rows, pack
from .retrieve import MODES, Retriever

ASK_SYSTEM = """You answer questions about a code base. Use only the context below.
Name the file and line of each fact. If the context does not contain the answer, say so
and name the symbol to look at next."""


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="codegraph", description="Code search with RAG + graph")
    p.add_argument("--config", help="path to codegraph.toml (default: ./codegraph.toml)")
    sub = p.add_subparsers(dest="cmd", required=True)
    ix = sub.add_parser("index", help="index changed files (incremental)")
    ix.add_argument("--rebuild", action="store_true", help="delete the index and start again")
    s = sub.add_parser("search", help="ranked symbols for a query")
    s.add_argument("query")
    s.add_argument("-k", type=int, default=10)
    s.add_argument("--mode", choices=MODES, default="graph")
    c = sub.add_parser("context", help="the packed context that get_context returns")
    c.add_argument("query")
    c.add_argument("--tokens", type=int, default=0)
    a = sub.add_parser("ask", help="answer a question with the chat model")
    a.add_argument("query")
    a.add_argument("--tokens", type=int, default=0)
    e = sub.add_parser("eval", help="compare retrieval modes on a questions.jsonl file")
    e.add_argument("questions", type=Path)
    e.add_argument("--json", action="store_true")
    o = sub.add_parser("outline", help="symbols of one file (what file_outline returns)")
    o.add_argument("path")
    sub.add_parser("status", help="index statistics")
    sub.add_parser("serve", help="start the MCP server on stdio")
    args = p.parse_args(argv)
    cfg = config.load(args.config)

    try:
        if args.cmd == "serve":
            from .mcp_server import build
            build(cfg).run()
            return 0
        if args.cmd == "index":
            stats = run_index(cfg, rebuild=args.rebuild, log=lambda m: print(m, file=sys.stderr))
            print(json.dumps(stats, indent=2))
            return 0
        r = Retriever(cfg)
        if args.cmd == "status":
            print(json.dumps(r.store.stats(), indent=2))
        elif args.cmd == "outline":
            print(json.dumps(r.graph.outline(args.path, cfg.root), indent=2))
        elif args.cmd == "search":
            hits, notes = r.search(args.query, k=args.k, mode=args.mode)
            for n in notes:
                print(f"note: {n}", file=sys.stderr)
            for row in hit_rows(r, hits):
                rel = f"  [{row['relation']}]" if row["relation"] else ""
                print(f"{row['score']:.3f}  {row['location']:<40} {row['symbol']}"
                      f"  ({','.join(row['found_by'])}){rel}")
        elif args.cmd in ("context", "ask"):
            hits, notes = r.search(args.query, k=25, mode="graph")
            ctx = pack(r, hits, args.tokens or cfg.context_tokens, notes)
            if args.cmd == "context":
                print(ctx)
            else:
                print(chat(cfg.chat, ASK_SYSTEM, f"Context:\n{ctx}\n\nQuestion: {args.query}"))
        elif args.cmd == "eval":
            report = evaluate(r, load_questions(args.questions))
            print(json.dumps(report, indent=2) if args.json else table(report))
        return 0
    except (IndexBusy, ModelChanged, ModelError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
