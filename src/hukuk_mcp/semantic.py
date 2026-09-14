"""Semantik sıralama: lexical → isteğe bağlı embedding → OpenCode Go LLM rerank."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import uuid
from pathlib import Path
from typing import Any

_log = logging.getLogger(__name__)
_SESSION_ID = os.getenv("OPENCODE_SESSION") or f"hukuk-mcp-{uuid.uuid4().hex}"
_USER_AGENT = os.getenv("RERANK_USER_AGENT") or "hukuk-mcp/0.1"

_TR = str.maketrans("İIÇĞÖŞÜıi", "iiçğöşüii")
_TOKEN = re.compile(r"[a-z0-9çğıöşü]+", re.I)
_JSON_LIST = re.compile(r"\[[\s\S]*?\]")

_DEFAULT_KEYS = (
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

_dotenv_loaded = False


def _load_dotenv() -> None:
    """Repo kökü veya CWD'deki .env — anahtar asla koda gömülmez."""
    global _dotenv_loaded
    if _dotenv_loaded:
        return
    _dotenv_loaded = True
    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parents[2] / ".env",
    ]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key = key.strip()
                val = val.strip().strip("'").strip('"')
                if key and key not in os.environ:
                    os.environ[key] = val
        except OSError:
            continue
        break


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
    tf = sum(d.count(t) for t in qset) / max(len(d), 1)
    length_pen = 1.0 / math.sqrt(max(len(d), 1) / 40)
    return round(overlap * 0.7 + min(tf, 1.0) * 0.3 * min(length_pen, 1.5), 4)


def item_blob(item: dict[str, Any], text_keys: tuple[str, ...] = ()) -> str:
    keys = text_keys or _DEFAULT_KEYS
    parts = [str(item.get(k) or "") for k in keys if item.get(k)]
    if not parts:
        parts = [str(v) for k, v in item.items() if k not in ("semantic_score", "rerank_method") and v]
    return " ".join(parts)


def rerank(query: str, items: list[dict[str, Any]], text_keys: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    ranked: list[dict[str, Any]] = []
    for item in items:
        scored = dict(item)
        scored["semantic_score"] = score_text(query, item_blob(item, text_keys))
        scored["rerank_method"] = "lexical"
        ranked.append(scored)
    ranked.sort(key=lambda x: x.get("semantic_score", 0), reverse=True)
    return ranked


_ollama_conf: tuple[str, str] | None | bool = False


async def detect_embedding() -> tuple[str, str, str] | None:
    """(base, model, kind) — kind: openai | ollama. Yoksa None."""
    _load_dotenv()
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


_DEFAULT_RERANK_MODELS = (
    "muse-spark-1.3-contributor",
    "deepseek-v4.1-flash",
)


def detect_llm_rerank() -> tuple[str, str, str] | None:
    """(base_url, primary_model, api_key) — zincir için llm_rerank_models bak."""
    _load_dotenv()
    key = (
        os.getenv("OPENCODE_API_KEY")
        or os.getenv("RERANK_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or ""
    ).strip()
    if not key:
        return None
    base = (
        os.getenv("RERANK_BASE_URL")
        or os.getenv("OPENCODE_BASE_URL")
        or "https://opencode.ai/zen/go/v1"
    ).rstrip("/")
    models = llm_rerank_models()
    return base, models[0], key


def llm_rerank_models() -> list[str]:
    """Öncelik sırası: Muse Spark → DeepSeek V4.1 Flash (dolu/hata yedek)."""
    _load_dotenv()
    raw = (os.getenv("RERANK_MODELS") or "").strip()
    if raw:
        return [m.strip() for m in raw.split(",") if m.strip()]
    primary = (
        os.getenv("RERANK_MODEL")
        or os.getenv("OPENCODE_RERANK_MODEL")
        or _DEFAULT_RERANK_MODELS[0]
    ).strip()
    fallback = (os.getenv("RERANK_FALLBACK_MODEL") or _DEFAULT_RERANK_MODELS[1]).strip()
    out: list[str] = []
    for m in (primary, fallback):
        if m and m not in out:
            out.append(m)
    return out or list(_DEFAULT_RERANK_MODELS)


def _llm_headers(api_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": _USER_AGENT,
        "x-opencode-session": _SESSION_ID,
    }


def _endpoint_for_model(base: str, model: str) -> tuple[str, str]:
    """(url, dialect) dialect: openai | anthropic | responses"""
    mid = model.lower()
    anthropic_models = {
        "qwen3.8-flash",
        "qwen3.8-max",
        "qwen3.7-max",
        "qwen3.7-plus",
        "qwen3.6-plus",
        "qwen3.5-plus",
        "minimax-m3",
        "minimax-m2.7",
        "minimax-m2.5",
    }
    responses_models = {
        "muse-spark-1.3-contributor",
        "muse-spark-1.2-contributor",
        "muse-spark-1.3",
        "muse-spark-1.2",
        "gpt-5.6-luna",
        "grok-4.5",
        "grok-4.6",
    }
    forced = (os.getenv("RERANK_DIALECT") or "").strip().lower()
    if forced == "anthropic" or mid in anthropic_models:
        root = base[:-3] if base.endswith("/v1") else base
        return f"{root.rstrip('/')}/v1/messages", "anthropic"
    if forced == "responses" or mid in responses_models or mid.startswith("muse-spark"):
        return f"{base}/responses", "responses"
    return f"{base}/chat/completions", "openai"


def _extract_text(body: dict[str, Any], dialect: str) -> str:
    if dialect == "anthropic":
        return "".join(
            str(b.get("text") or "")
            for b in (body.get("content") or [])
            if isinstance(b, dict) and b.get("type") == "text"
        )
    if dialect == "responses":
        if body.get("output_text"):
            return str(body["output_text"])
        parts: list[str] = []
        for item in body.get("output") or []:
            if not isinstance(item, dict):
                continue
            for block in item.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") in ("output_text", "text"):
                    parts.append(str(block.get("text") or ""))
                elif block.get("type") == "refusal":
                    parts.append(str(block.get("refusal") or ""))
        return "".join(parts)
    return str(
        ((body.get("choices") or [{}])[0].get("message") or {}).get("content")
        or body.get("output_text")
        or ""
    )


async def _llm_complete(base: str, model: str, api_key: str, system: str, user: str) -> str | None:
    """Tek model çağrısı; hata/doluysa None."""
    url, dialect = _endpoint_for_model(base, model)
    if dialect == "anthropic":
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": 256,
            "temperature": 0,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
    elif dialect == "responses":
        payload = {
            "model": model,
            "temperature": 0,
            "input": [
                {"role": "developer", "content": system},
                {"role": "user", "content": user},
            ],
        }
    else:
        payload = {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
    try:
        import httpx

        async with httpx.AsyncClient(timeout=45.0) as client:
            response = await client.post(url, headers=_llm_headers(api_key), json=payload)
            if response.status_code >= 400:
                _log.warning(
                    "LLM %s HTTP %s: %s",
                    model,
                    response.status_code,
                    response.text[:240],
                )
                return None
            return _extract_text(response.json(), dialect) or None
    except Exception as exc:
        _log.warning("LLM %s failed: %s", model, exc)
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
    texts = [query] + [item_blob(item) for item in items]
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
        scored["rerank_method"] = "embedding"
        ranked.append(scored)
    ranked.sort(key=lambda x: x.get("semantic_score", 0), reverse=True)
    return ranked


def _parse_order(text: str, n: int) -> list[int] | None:
    match = _JSON_LIST.search(text or "")
    if not match:
        return None
    try:
        raw = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(raw, list):
        return None
    order: list[int] = []
    seen: set[int] = set()
    for x in raw:
        try:
            i = int(x)
        except (TypeError, ValueError):
            continue
        if 1 <= i <= n and i not in seen:
            order.append(i)
            seen.add(i)
    if len(order) < max(1, n // 3):
        return None
    for i in range(1, n + 1):
        if i not in seen:
            order.append(i)
    return order


async def llm_rerank(query: str, items: list[dict[str, Any]], text_keys: tuple[str, ...] = ()) -> list[dict[str, Any]] | None:
    """OpenCode Go ile adayları anlamca sırala; Muse doluysa DeepSeek V4.1 Flash."""
    conf = detect_llm_rerank()
    if not conf or not items:
        return None
    base, _, key = conf
    cap = int(os.getenv("RERANK_MAX_ITEMS") or "25")
    pool = items[: max(1, min(cap, len(items)))]
    lines = []
    for i, item in enumerate(pool, start=1):
        blob = item_blob(item, text_keys)[:420].replace("\n", " ")
        lines.append(f"{i}. {blob}")
    system = (
        "Türk hukuku arama sonuçlarını yeniden sıralayan asistansın. "
        "Kullanıcı sorusuna hukuki anlamca en yakın adayları öne al; "
        "kelime birebir aynı olmasa da eş anlam / kurumsal dil bağla "
        "(ör. boşanma ≈ evlilik birliğinin sarsılması, TMK 166). "
        "Yalnızca JSON dizi döndür: aday numaralarının en iyiden en kötüye sırası. "
        "Örnek: [3,1,5,2,4]. Açıklama yazma."
    )
    user = f"Sorgu: {query}\n\nAdaylar:\n" + "\n".join(lines)

    content = None
    used_model = ""
    for model in llm_rerank_models():
        content = await _llm_complete(base, model, key, system, user)
        if not content:
            continue
        order = _parse_order(str(content), len(pool))
        if order:
            used_model = model
            break
        _log.warning("LLM %s parse failed: %s", model, str(content)[:180])
        content = None

    if not content or not used_model:
        return None
    order = _parse_order(str(content), len(pool))
    if not order:
        return None

    ranked: list[dict[str, Any]] = []
    n = len(pool)
    for rank, idx in enumerate(order):
        item = dict(pool[idx - 1])
        item["semantic_score"] = round(1.0 - rank / max(n, 1), 4)
        item["rerank_method"] = f"llm:{used_model}"
        ranked.append(item)
    for item in items[len(pool) :]:
        extra = dict(item)
        extra.setdefault("semantic_score", 0.0)
        extra.setdefault("rerank_method", "lexical_tail")
        ranked.append(extra)
    return ranked


async def expand_query(query: str) -> list[str]:
    """LLM ile kısa hukuki arama varyantları (isteğe bağlı, RERANK_EXPAND=1)."""
    conf = detect_llm_rerank()
    if not conf or not query.strip():
        return [query]
    if os.getenv("RERANK_EXPAND", "").strip() not in ("1", "true", "yes", "on"):
        return [query]
    base, _, key = conf
    system = (
        "Türk hukuku arama yardımcısısın. Verilen sorguyu en fazla 3 kısa "
        "arama ifadesine çevir (orijinal + eş anlamlı / kanun dili). "
        "Yalnızca JSON dizi döndür, örn. [\"boşanma\",\"evlilik birliğinin sarsılması\"]."
    )
    content = None
    for model in llm_rerank_models():
        content = await _llm_complete(base, model, key, system, query)
        if content and _JSON_LIST.search(str(content)):
            break
        content = None
    if not content:
        return [query]
    match = _JSON_LIST.search(str(content))
    if not match:
        return [query]
    try:
        raw = json.loads(match.group(0))
    except json.JSONDecodeError:
        return [query]
    out: list[str] = []
    seen: set[str] = set()
    for q in [query, *raw]:
        s = str(q).strip()
        key_s = normalize(s)
        if s and key_s not in seen:
            seen.add(key_s)
            out.append(s)
    return out[:4] or [query]


async def apply(
    query: str,
    items: list[dict[str, Any]],
    enabled: bool = True,
    text_keys: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    if not enabled or not query or not items:
        return items
    _load_dotenv()

    # Önce lexical ile zayıf adayları ayıkla; LLM bu sırayı görür
    lexical = rerank(query, items, text_keys=text_keys)

    llm = await llm_rerank(query, lexical, text_keys=text_keys)
    if llm:
        return llm

    embedded = await embed_rerank(query, lexical)
    if embedded:
        return embedded

    return lexical


def _cosine(a: list[float], b: list[float]) -> float:
    num = sum(x * y for x, y in zip(a, b))
    da = math.sqrt(sum(x * x for x in a))
    db = math.sqrt(sum(y * y for y in b))
    if da == 0 or db == 0:
        return 0.0
    return num / (da * db)
