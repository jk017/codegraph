# codegraph

Code search for small local models. codegraph indexes a code base and gives an AI agent
(OpenCode, or any MCP client) a small, ranked context: the code that answers a question,
plus its callers, callees and parent classes from a code graph.

- **Hybrid search:** keyword search (BM25), symbol names and vector search, combined with Reciprocal Rank Fusion.
- **Code graph:** calls, inheritance, traits, includes and `new` for **PHP, C and C++**. Other text files are indexed as line windows.
- **Small context:** full code for the best hits, one-line signatures for related code, inside a token budget.
- **No servers:** one SQLite file in `.codegraph/`. Dependencies: `numpy`, `requests`, `mcp`.
- **Works without an embedding model.** You can add vectors later without parsing again.

---

## Contents

1. [Requirements](#1-requirements)
2. [Install the tool](#2-install-the-tool)
3. [Set up a repo](#3-set-up-a-repo)
4. [Choose the embeddings](#4-choose-the-embeddings)
5. [Index and test](#5-index-and-test)
6. [Connect OpenCode (MCP)](#6-connect-opencode-mcp)
7. [Optional: a local chat model](#7-optional-a-local-chat-model)
8. [Keep the index current](#8-keep-the-index-current)
9. [Measure the quality](#9-measure-the-quality)
10. [Troubleshooting](#10-troubleshooting)
11. [How it works](#11-how-it-works)
12. [Limits](#12-limits)
13. [Development](#13-development)

---

## 1. Requirements

- Python **3.11** or newer (`python3 --version`)
- macOS, Linux or Windows
- Optional: [Ollama](https://ollama.com) for local embeddings or a local chat model
- Optional: [OpenCode](https://opencode.ai) or another MCP client

## 2. Install the tool

Do this one time for each machine.

```bash
git clone <this-repo-url> ~/Dev/codegraph
cd ~/Dev/codegraph
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e .
codegraph -h                       # shows the commands
```

Write down the full path of the command. OpenCode needs it in step 6:

```bash
which codegraph                    # e.g. /Users/you/Dev/codegraph/.venv/bin/codegraph
```

## 3. Set up a repo

Do this one time for each code base.

```bash
cd ~/Dev/my-project
cp ~/Dev/codegraph/codegraph.example.toml codegraph.toml
echo ".codegraph/" >> .gitignore
```

`root = "."` in `codegraph.toml` means "the folder of this file". A relative `root` is always
resolved from the folder of the config file. To use a config file in another place, set an absolute `root`
and run `codegraph --config /path/to/codegraph.toml <command>`, or set `CODEGRAPH_CONFIG`.

Each `[section]` can be in the file only once. If you change a section, edit it; do not add a second one.

## 4. Choose the embeddings

Select **one** `[embedding]` block in `codegraph.toml`.

**A) No embedding model (start here).** Keyword + symbol + graph search:

```toml
[embedding]
provider = "none"
```

**B) Ollama on your machine.** It loads the model on demand:

```bash
ollama pull qwen3-embedding:0.6b
```
```toml
[embedding]
provider = "ollama"
base_url = "http://localhost:11434"
model = "qwen3-embedding:0.6b"
query_prefix = "Instruct: Given a question about a code base, retrieve the code that answers it\nQuery: "
batch_size = 16
```

For `nomic-embed-text`, use `query_prefix = "search_query: "` and `document_prefix = "search_document: "`.

**C) A shared server (OpenAI-compatible, for example LiteLLM or vLLM):**

```toml
[embedding]
provider = "openai"
base_url = "https://<your-llm-server>/v1"
model = "<embedding model id from GET /v1/models>"
api_key_env = "MY_API_KEY"          # the name of an environment variable, never the key itself
```

Rules:
- Changing from `none` to a model only adds vectors. Run `codegraph index`; it parses nothing again.
- Changing from one model to another needs `codegraph index --rebuild`. Vectors of two models cannot be mixed.
- At search time, the same model must be available, because each question is embedded. If it is not available, search continues with keyword + graph and shows a note.

## 5. Index and test

```bash
cd ~/Dev/my-project
codegraph index                                  # first run: all files; later runs: only changes
codegraph status                                 # files, symbols, edges, chunks without vector
codegraph search "where is the order saved"      # ranked symbols, with the channels that found them
codegraph outline src/Order/OrderService.php     # classes and methods of one file
codegraph context "how are orders saved" --tokens 2000   # the context that the agent gets
```

| Command | Result |
|---|---|
| `codegraph index [--rebuild]` | update the index (incremental) or build it again |
| `codegraph status` | index size and age |
| `codegraph search "q" [-k 10] [--mode graph\|hybrid\|keyword\|vector]` | ranked symbols |
| `codegraph context "q" [--tokens N]` | packed context, as the MCP tool `get_context` gives it |
| `codegraph outline <path>` | symbols of one file (absolute path, relative path or file name) |
| `codegraph ask "q"` | answer from the chat model in `[chat]` |
| `codegraph eval questions.jsonl [--json]` | recall@5, recall@10 and MRR for each search mode |
| `codegraph serve` | MCP server on stdio (OpenCode starts this) |

## 6. Connect OpenCode (MCP)

You do not start a server yourself. OpenCode starts `codegraph serve` as a subprocess and talks
to it over stdin/stdout.

**6.1 Add the server.** Create `opencode.json` in the repo root (or merge the `mcp` block into it):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "codegraph": {
      "type": "local",
      "command": [
        "/Users/you/Dev/codegraph/.venv/bin/codegraph",
        "--config",
        "/Users/you/Dev/my-project/codegraph.toml",
        "serve"
      ],
      "enabled": true
    }
  }
}
```

- Use **full paths**. `~` does not work in `command`, because no shell expands it.
- Use the path from `which codegraph`, because OpenCode does not activate your virtual environment.
- One global entry for all repos: put the block in `~/.config/opencode/opencode.json(c)` without
  `--config`. The server then reads `./codegraph.toml` of the folder where you start `opencode`.
  Check it with the tool `index_status` in a second repo.

**6.2 Tell the model to use the tools.** Create `AGENTS.md` in the repo root:

```markdown
## Code search (required)

This repo has a code index (codegraph). Use it before you read or grep files.

1. For each question about the code, call `codegraph_get_context` first, with the question as the query.
2. To follow calls, use `codegraph_get_callers` and `codegraph_get_callees`.
3. To read one function or class, use `codegraph_get_symbol`.
4. To see the structure of a file, use `codegraph_file_outline`.
5. Open whole files or use grep only when these tools do not give the answer.
```

Use the tool names that your client shows (step 6.3). OpenCode usually adds the server name as a prefix.

**6.3 Check it.**

```bash
cd ~/Dev/my-project
opencode mcp list            # codegraph must show as connected
```

In a **new** OpenCode session:
1. Ask *"Which codegraph tools do you have?"*. The model must list them.
2. Ask a code question without the tool name. A `codegraph_get_context` block must appear in the chat.

**MCP tools:**

| Tool | Use |
|---|---|
| `get_context(query, max_tokens)` | first call: ranked code + related signatures |
| `search_code(query, limit)` | candidates without code |
| `get_symbol(name)` | source of one function, or the outline of a class |
| `get_callers(name, depth)` / `get_callees(name, depth)` | follow the call graph (depth 1 to 3) |
| `file_outline(path)` | classes and methods of one file |
| `index_status()` / `reindex()` | maintenance |

## 7. Optional: a local chat model

For `codegraph ask` and as a model in OpenCode.

**7.1 Give the model a large context.** Ollama uses a small default context (often 4096 tokens).
Agent prompts are much larger. Make a 64k variant:

```bash
ollama pull <model>
printf 'FROM <model>\nPARAMETER num_ctx 65536\n' > Modelfile
ollama create <model>-64k -f Modelfile
ollama run <model>-64k "hello" >/dev/null
ollama ps                     # CONTEXT must show 65536
```

Or set it for all models: the context slider in the Ollama app settings, or
`launchctl setenv OLLAMA_CONTEXT_LENGTH 65536` (macOS app) and restart Ollama.

**7.2 codegraph:**

```toml
[chat]
provider = "ollama"
base_url = "http://localhost:11434"
model = "<model>-64k"
```

**7.3 OpenCode** (`~/.config/opencode/opencode.json(c)`, inside `"provider"`):

```jsonc
"ollama-local": {
  "npm": "@ai-sdk/openai-compatible",
  "name": "Ollama (local)",
  "options": { "baseURL": "http://localhost:11434/v1" },
  "models": {
    "<model>-64k": { "name": "<model> (local, 64k)", "limit": { "context": 65536, "output": 8192 } }
  }
}
```

Do not call the provider `ollama` if `ollama` is in `disabled_providers`. If your config has
`experimental.policies` that allow only one provider, a local provider is blocked. Ask your
admin before you change that policy.

## 8. Keep the index current

Run `codegraph index` after each pull. A git hook does it for you:

```bash
cat > .git/hooks/post-merge <<'EOF'
#!/bin/sh
/Users/you/Dev/codegraph/.venv/bin/codegraph index >/dev/null 2>&1 &
EOF
chmod +x .git/hooks/post-merge
```

The agent can also call the MCP tool `reindex`. A run that stops (crash, server down) continues at
the next run. A second run at the same time is blocked by a file lock.

## 9. Measure the quality

Collect 20 to 50 real questions from your team, with the symbols or files that a good answer needs.
See `questions.example.jsonl`:

```json
{"q": "how is an order saved to the database?", "expect": ["OrderService::save", "OrderRepository::persist"]}
```

```bash
codegraph eval questions.jsonl
```
```
mode       recall@5  recall@10    MRR  missed
vector        …          …        …     …
keyword       …          …        …     …
hybrid        …          …        …     …
graph         …          …        …     …
```

Change one setting at a time and compare. Keep `questions.jsonl` in the project repo.

## 10. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `invalid choice: 'outline'` | old version installed | `git pull`, then `pip install -e .` |
| `Cannot declare ('embedding',) twice` | a section is in `codegraph.toml` two times | delete the old section |
| `No index at …/index.sqlite` | wrong folder, or no index yet | `cd` to the repo, or use `--config`; run `codegraph index` |
| `status` shows `files: 0` | `root` points to the wrong folder | check `root` in `codegraph.toml` |
| `file_outline` says "not in the index" | file excluded, > 1 MB, or new | check `exclude_dirs`, `max_file_bytes`; run `codegraph index` |
| `file_outline` says "no classes or functions" | text file or a language without a parser | use `search_code` |
| `Index has vectors from …` | embedding model changed | `codegraph index --rebuild` |
| "Vector search is off for this query" | embedding server not reachable | start Ollama, or check `base_url` |
| `opencode mcp list`: failed | wrong path in `command` | run the command by hand to see the error |
| model never calls the tools | weak instruction, or a very small model | stricter `AGENTS.md`; test with a larger model |
| "prompt is longer than the context length" | Ollama runs with a 4096-token context | step 7.1, check with `ollama ps` |
| config error in `opencode.json(c)` | JSON syntax (a missing `"` or `,`) | read the line in the error message |

## 11. How it works

```
index:  files ─► changed? (mtime, SHA-1) ─► parse: symbols + edges ─► chunks ─► SQLite + FTS5
                                                                   └► resolve edges across files ─► embed missing chunks
search: question ─► vector top-k ┐
                 ─► BM25 top-k   ├─► RRF fusion ─► graph expansion (2 hops, hub penalty) ─► pack to token budget
                 ─► symbol match ┘
```

| File | Responsibility |
|---|---|
| `lexer.py` | mask strings, comments and inactive `#if` branches (offsets stay the same) |
| `parsers/scopes.py` | brace walker: namespace, class, function |
| `parsers/php.py`, `parsers/cfamily.py` | symbols and edges for each language |
| `chunker.py` | functions, class outlines, file-level code; split with overlap |
| `store.py` | SQLite schema, FTS5 triggers, one transaction for each file |
| `resolve.py` | link edge names to symbols (imports, namespaces, inheritance, same language only) |
| `indexer.py` | incremental run, OS file lock, embedding with resume |
| `client.py` | OpenAI-compatible and Ollama clients, retries |
| `retrieve.py` | search channels, RRF, graph expansion |
| `graph.py` | edge weights, hub penalty, callers / callees, file outline |
| `pack.py` | token budget: code for top hits, signatures for neighbors |
| `mcp_server.py`, `cli.py`, `evaluate.py` | interfaces |

## 12. Limits

- The parsers are heuristic, not compilers. Calls through untyped variables (`$x->save()`,
  `obj.save()`) are linked only when the method name is unique, with low confidence.
- C/C++ macros are not expanded. Of each `#if` group, only the first branch (or the `#else` of `#if 0`) is parsed.
- One index for each repo. To search two repos in one session, add two MCP servers with different names.
- Vector search is brute force in NumPy. It is fast up to about 500k chunks.
- A change of `[chunking]` or of the embedding model needs `codegraph index --rebuild`.

## 13. Development

```bash
pip install -e ".[dev]"
pytest -q                     # 41 tests
```

To add a language, write `parsers/<language>.py` with a function `parse(path, text) -> ParseResult`,
and add its file extensions to `LANGUAGES` in `parsers/__init__.py`.

**Security:** never put API keys in `codegraph.toml` or `opencode.json`. Use environment variables
(`api_key_env` in codegraph, `{env:NAME}` in OpenCode).
