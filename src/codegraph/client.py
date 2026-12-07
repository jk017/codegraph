"""Model server clients: embeddings and chat (OpenAI-compatible or Ollama)."""
import hashlib
import time

import numpy as np
import requests

from .config import Endpoint
from .textutil import IDENT, split_ident


class ModelError(RuntimeError):
    pass


def _post(ep: Endpoint, path: str, payload: dict, retries: int = 3) -> dict:
    headers = {"Authorization": f"Bearer {ep.api_key}"} if ep.api_key else {}
    url = ep.base_url.rstrip("/") + path
    error = None
    for attempt in range(retries):
        try:
            r = requests.post(url, json=payload, headers=headers, timeout=ep.timeout)
            if r.status_code < 500 and r.status_code != 429:
                if not r.ok:  # 4xx other than 429 do not get better with a retry
                    raise ModelError(f"{r.status_code} from {url}: {r.text[:300]}")
                return r.json()
            error = f"{r.status_code} from {url}: {r.text[:300]}"
        except requests.RequestException as exc:
            error = f"{type(exc).__name__} for {url}: {exc}"
        time.sleep(2 ** attempt)
    raise ModelError(error)


def _normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    return (m / np.where(norms == 0, 1, norms)).astype(np.float32)


class Embedder:
    def __init__(self, ep: Endpoint):
        self.ep = ep
        self.enabled = ep.provider != "none"
        self.model_id = f"{ep.provider}:{ep.model}" if self.enabled else "none"
        if ep.provider not in ("openai", "ollama", "hash", "none"):
            raise ValueError(f"Unknown embedding provider '{ep.provider}'")
        if ep.provider in ("openai", "ollama") and not (ep.base_url and ep.model):
            raise ValueError("Set embedding.base_url and embedding.model in codegraph.toml")

    def embed(self, texts: list[str], query: bool = False) -> np.ndarray:
        """Return one L2-normalized float32 row for each text."""
        prefix = self.ep.query_prefix if query else self.ep.document_prefix
        texts = [(prefix + t)[:self.ep.max_chars] or " " for t in texts]
        if self.ep.provider == "hash":
            return _normalize(np.stack([_hash_vector(t) for t in texts]))
        if self.ep.provider == "ollama":
            data = _post(self.ep, "/api/embed", {"model": self.ep.model, "input": texts})
            rows = data["embeddings"]
        else:
            data = _post(self.ep, "/embeddings", {"model": self.ep.model, "input": texts})
            rows = [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]
        if len(rows) != len(texts):
            raise ModelError(f"Server gave {len(rows)} vectors for {len(texts)} texts")
        return _normalize(np.asarray(rows, dtype=np.float32))


def _hash_vector(text: str, dim: int = 512) -> np.ndarray:
    """Offline test embedder: hashed identifier parts. It has no real semantics."""
    v = np.zeros(dim, dtype=np.float32)
    for ident in IDENT.findall(text):
        for word in {ident.lower(), *split_ident(ident)}:
            h = int.from_bytes(hashlib.blake2b(word.encode(), digest_size=8).digest(), "little")
            v[h % dim] += 1.0 if (h >> 63) & 1 else -1.0
    return np.sign(v) * np.log1p(np.abs(v))


def chat(ep: Endpoint, system: str, user: str) -> str:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if ep.provider == "ollama":
        data = _post(ep, "/api/chat", {"model": ep.model, "messages": messages, "stream": False})
        return data["message"]["content"]
    data = _post(ep, "/chat/completions", {"model": ep.model, "messages": messages,
                                            "temperature": 0.1})
    return data["choices"][0]["message"]["content"]
