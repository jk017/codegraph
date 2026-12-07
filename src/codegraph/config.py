"""Configuration from codegraph.toml. Secrets come only from environment variables."""
import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

TEXT_EXTS = (".js", ".ts", ".tsx", ".vue", ".py", ".java", ".cs", ".go", ".rs", ".sql", ".twig",
             ".xml", ".yaml", ".yml", ".json", ".ini", ".cfg", ".md", ".txt", ".sh", ".cmake")


@dataclass
class Endpoint:
    provider: str = "openai"  # openai | ollama | hash | none
    base_url: str = ""
    model: str = ""
    api_key_env: str = "CONOVA_API_KEY"
    timeout: float = 60.0
    batch_size: int = 32
    max_chars: int = 6000  # longer texts are cut before they go to the server
    query_prefix: str = ""  # some embedding models need a task prefix
    document_prefix: str = ""

    @property
    def api_key(self) -> str:
        return os.environ.get(self.api_key_env, "")


@dataclass
class Config:
    root: Path = Path(".")
    index_dir: Path = Path(".codegraph")
    text_extensions: tuple = TEXT_EXTS
    exclude_dirs: tuple = (".git", ".svn", ".hg", "vendor", "node_modules", "build", "dist",
                           "cache", ".idea", ".vscode", ".codegraph", "__pycache__")
    exclude_globs: tuple = ("*.min.js", "*.min.css", "*.lock", "*.map")
    max_file_bytes: int = 1_000_000
    chunk_tokens: int = 400
    chunk_lines: int = 120
    chunk_overlap: int = 5
    top_k: int = 30
    rrf_k: int = 60
    graph_hops: int = 2
    graph_fanout: int = 15
    graph_seeds: int = 8
    context_tokens: int = 3000
    embedding: Endpoint = field(default_factory=lambda: Endpoint(provider="none"))
    chat: Endpoint = field(default_factory=lambda: Endpoint(model="qwen3.8-27b"))

    @property
    def db_path(self) -> Path:
        return self.index_dir / "index.sqlite"


def _apply(obj, values: dict, where: str):
    known = {f.name: f for f in fields(obj)}
    for key, value in values.items():
        if key not in known:
            raise ValueError(f"Unknown setting '{key}' in [{where}]")
        current = getattr(obj, key)
        setattr(obj, key, tuple(value) if isinstance(current, tuple) else value)


def load(path: str | Path | None = None) -> Config:
    """Find the config: argument, $CODEGRAPH_CONFIG, ./codegraph.toml. No file gives defaults."""
    path = Path(path or os.environ.get("CODEGRAPH_CONFIG", "codegraph.toml"))
    cfg = Config()
    if path.is_file():
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        _apply(cfg.embedding, data.pop("embedding", {}), "embedding")
        _apply(cfg.chat, data.pop("chat", {}), "chat")
        for section, values in data.items():
            _apply(cfg, values, section)
        base = path.resolve().parent
    else:
        base = Path.cwd()
    cfg.root = (base / cfg.root).resolve()
    cfg.index_dir = (cfg.root / cfg.index_dir).resolve()
    return cfg
