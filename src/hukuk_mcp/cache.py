"""Yerel SQLite önbellek: tekrarlayan karar metinleri 429'a gitmesin."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

SEARCH_TTL = 6 * 3600
DOC_TTL = 7 * 24 * 3600


def cache_path() -> Path:
    folder = Path.cwd() / ".hukuk-cache"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "cache.sqlite"


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(cache_path())
    conn.execute(
        "CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL, exp REAL NOT NULL)"
    )
    return conn


def get(key: str) -> dict[str, Any] | None:
    now = time.time()
    with _conn() as conn:
        row = conn.execute("SELECT v, exp FROM kv WHERE k = ?", (key,)).fetchone()
        if not row:
            return None
        if row[1] < now:
            conn.execute("DELETE FROM kv WHERE k = ?", (key,))
            return None
        try:
            data = json.loads(row[0])
        except json.JSONDecodeError:
            return None
        if isinstance(data, dict):
            data["_cached"] = True
            return data
    return None


def put(key: str, value: dict[str, Any], ttl: float = DOC_TTL) -> None:
    payload = {k: v for k, v in value.items() if k != "_cached"}
    with _conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO kv (k, v, exp) VALUES (?, ?, ?)",
            (key, json.dumps(payload, ensure_ascii=False), time.time() + ttl),
        )


def search_key(**parts: Any) -> str:
    return "search:" + json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)


def doc_key(kind: str, document_id: str) -> str:
    return f"doc:{kind}:{document_id}"
