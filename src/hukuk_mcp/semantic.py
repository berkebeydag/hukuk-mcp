"""Anahtarsız semantik sıralama: belirteç örtüşmesi + isteğe bağlı embedding."""

from __future__ import annotations

import math
import os
import re
from typing import Any

_TR = str.maketrans("İIÇĞÖŞÜıi", "iiçğöşüii")
_TOKEN = re.compile(r"[a-z0-9çğıöşü]+", re.I)


def normalize(text: str) -> str:
    return (text or "").translate(_TR).lower()


def tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(normalize(text)) if len(t) > 1]


def score_text(query: str, document: str) -> float:
    q = tokens(query)
    d = tokens(document)
    if not q or not d:
        return 0.0
    qset, dset = set(q), set(d)
    overlap = len(qset & dset) / len(qset)
    # TF of query terms in document
    tf = sum(d.count(t) for t in qset) / max(len(d), 1)
    length_pen = 1.0 / math.sqrt(max(len(d), 1) / 40)
    return round(overlap * 0.7 + min(tf, 1.0) * 0.3 * min(length_pen, 1.5), 4)


def rerank(query: str, items: list[dict[str, Any]], text_keys: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    keys = text_keys or (
        "baslik",
        "title",
        "ozet",
        "konu",
        "daire",
        "esas_no",
        "karar_no",
        "referans",
        "mevzuat_adi",
    )
    ranked: list[dict[str, Any]] = []
    for item in items:
        blob = " ".join(str(item.get(k) or "") for k in keys)
        scored = dict(item)
        scored["semantic_score"] = score_text(query, blob)
        ranked.append(scored)
    ranked.sort(key=lambda x: x.get("semantic_score", 0), reverse=True)
    return ranked


_ollama_conf: tuple[str, str] | None | bool = False


async def detect_embedding() -> tuple[str, str, str] | None:
    """(base, model, kind) — kind: openai | ollama. Yoksa None."""
    env_base = os.getenv("EMBEDDING_BASE_URL") or os.getenv("LOCAL_EMBEDDING_BASE_URL")
    env_model = os.getenv("EMBEDDING_MODEL") or os.getenv("LOCAL_EMBEDDING_MODEL")
    if env_base and env_model:
        return env_base.rstrip("/"), env_model, "openai"
    global _ollama_conf
    if _ollama_conf is False:
        _ollama_conf = await _probe_ollama()
    if isinstance(_ollama_conf, tuple):
        return _ollama_conf[0], _ollama_conf[1], "ollama"
    return None


async def _probe_ollama() -> tuple[str, str] | None:
    try:
        import httpx

        async with httpx.AsyncClient(timeout=2.0) as client:
            response = await client.get("http://127.0.0.1:11434/api/tags")
            response.raise_for_status()
            names = [str(m.get("name") or "") for m in (response.json().get("models") or [])]
    except Exception:
        return None
    preferred = ("nomic-embed-text", "bge-m3", "mxbai-embed-large", "all-minilm")
    chosen = ""
    for pref in preferred:
        for name in names:
            if pref in name.lower():
                chosen = name
                break
        if chosen:
            break
    if not chosen:
        for name in names:
            if "embed" in name.lower():
                chosen = name
                break
    if not chosen:
        return None
    return "http://127.0.0.1:11434", chosen


async def embed_rerank(query: str, items: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """Yerel Ollama veya OPENAI_COMPAT embedding varsa kosinüs."""
    conf = await detect_embedding()
    if not conf:
        return None
    base, model, kind = conf
    key = os.getenv("OPENAI_API_KEY") or os.getenv("OPENROUTER_API_KEY") or os.getenv("OLLAMA_API_KEY") or ""
    texts = [query] + [
        " ".join(str(v) for k, v in item.items() if k != "semantic_score" and v)
        for item in items
    ]
    try:
        import httpx

        async with httpx.AsyncClient(timeout=30.0) as client:
            if kind == "ollama":
                vectors = []
                for text in texts:
                    response = await client.post(
                        f"{base}/api/embeddings",
                        json={"model": model, "prompt": text},
                    )
                    if response.status_code == 404:
                        response = await client.post(
                            f"{base}/api/embed",
                            json={"model": model, "input": text},
                        )
                    response.raise_for_status()
                    body = response.json()
                    vec = body.get("embedding") or (body.get("embeddings") or [[]])[0]
                    vectors.append(vec)
            else:
                headers = {"Content-Type": "application/json"}
                if key:
                    headers["Authorization"] = f"Bearer {key}"
                url = base if base.endswith("/embeddings") else f"{base.rstrip('/')}/embeddings"
                if "/v1" not in url and not url.endswith("embeddings"):
                    url = f"{base.rstrip('/')}/v1/embeddings"
                response = await client.post(
                    url,
                    headers=headers,
                    json={"model": model, "input": texts},
                )
                response.raise_for_status()
                vectors = [row["embedding"] for row in response.json()["data"]]
    except Exception:
        return None
    if len(vectors) != len(texts):
        return None
    qv = vectors[0]
    ranked: list[dict[str, Any]] = []
    for item, vec in zip(items, vectors[1:]):
        scored = dict(item)
        scored["semantic_score"] = round(_cosine(qv, vec), 4)
        ranked.append(scored)
    ranked.sort(key=lambda x: x.get("semantic_score", 0), reverse=True)
    return ranked


async def apply(
    query: str,
    items: list[dict[str, Any]],
    enabled: bool = True,
    text_keys: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    if not enabled or not query or not items:
        return items
    embedded = await embed_rerank(query, items)
    if embedded:
        return embedded
    return rerank(query, items, text_keys=text_keys)


def _cosine(a: list[float], b: list[float]) -> float:
    num = sum(x * y for x, y in zip(a, b))
    da = math.sqrt(sum(x * x for x in a))
    db = math.sqrt(sum(y * y for y in b))
    if da == 0 or db == 0:
        return 0.0
    return num / (da * db)
