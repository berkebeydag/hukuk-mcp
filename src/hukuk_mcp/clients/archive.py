"""Async HTTP client for the remote SQLite FTS5 legal archive API."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

ARCHIVE_PREFIX = "arsiv:"
_CONFIG_PATH = Path.home() / ".hukuk-mcp" / "config.json"

COURT_TYPE_TO_ARCHIVE_SOURCE: dict[str, str] = {
    "YARGITAYKARARI": "yargitay",
    "DANISTAYKARAR": "danistay",
    "YERELHUKUK": "emsal",
    "ISTINAFHUKUK": "emsal",
    "KYB": "yargitay",
}


def _load_config() -> tuple[str, str]:
    url = os.environ.get("HUKUK_ARCHIVE_URL", "").strip().rstrip("/")
    key = os.environ.get("HUKUK_ARCHIVE_API_KEY", "").strip()
    if url and key:
        return url, key
    if _CONFIG_PATH.is_file():
        try:
            data = json.loads(_CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if not url:
                url = str(data.get("archive_url") or "").strip().rstrip("/")
            if not key:
                key = str(data.get("archive_api_key") or "").strip()
        except Exception:
            pass
    return url, key


def parse_archive_id(document_id: str) -> tuple[str, str] | None:
    """Parse 'arsiv:<source>:<document_id>' into (source, document_id) or None."""
    if not document_id or not document_id.startswith(ARCHIVE_PREFIX):
        return None
    rest = document_id[len(ARCHIVE_PREFIX) :]
    if ":" not in rest:
        return None
    source, doc_id = rest.split(":", 1)
    if not source or not doc_id:
        return None
    return source.strip().lower(), doc_id.strip()


def make_archive_id(source: str, document_id: str) -> str:
    return f"{ARCHIVE_PREFIX}{source}:{document_id}"


class ArchiveClient:
    """Client for the read-only OCI archive search service."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        *,
        timeout: float = 10.0,
    ) -> None:
        self._explicit_url = base_url.rstrip("/") if base_url else None
        self._explicit_key = api_key
        self.timeout = timeout

    def _credentials(self) -> tuple[str, str]:
        if self._explicit_url is not None:
            return self._explicit_url, self._explicit_key or ""
        return _load_config()

    def is_configured(self) -> bool:
        url, _ = self._credentials()
        return bool(url)

    def _headers(self, key: str) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    async def health(self) -> dict[str, Any]:
        url, key = self._credentials()
        if not url:
            return {"error": "archive_not_configured"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(f"{url}/health", headers=self._headers(key))
                resp.raise_for_status()
                return resp.json()
        except Exception as exc:
            return {"error": f"archive_error: {exc}"}

    async def search(
        self,
        *,
        q: str = "",
        sources: list[str] | None = None,
        court: str = "",
        year_from: int | None = None,
        year_to: int | None = None,
        esas_no: str = "",
        karar_no: str = "",
        page: int = 1,
        limit: int = 10,
    ) -> dict[str, Any]:
        url, key = self._credentials()
        if not url:
            return {"error": "archive_not_configured", "decisions": []}
        params: dict[str, Any] = {"page": page, "limit": limit}
        if q:
            params["q"] = q
        if sources:
            params["sources"] = ",".join(sources)
        if court:
            params["court"] = court
        if year_from is not None:
            params["year_from"] = year_from
        if year_to is not None:
            params["year_to"] = year_to
        if esas_no:
            params["esas_no"] = esas_no
        if karar_no:
            params["karar_no"] = karar_no
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(
                    f"{url}/v1/search", params=params, headers=self._headers(key)
                )
                if resp.status_code == 401:
                    return {"error": "archive_unauthorized", "decisions": []}
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            return {"error": f"archive_error: {exc}", "decisions": []}

        # Normalize items into standard MCP decision shape
        normalized: list[dict[str, Any]] = []
        for item in data.get("decisions") or []:
            src = item.get("source", "")
            raw_id = item.get("document_id", "")
            urls = item.get("urls") or {}
            normalized.append(
                {
                    "document_id": make_archive_id(src, raw_id),
                    "id": make_archive_id(src, raw_id),
                    "document_url": make_archive_id(src, raw_id),
                    "raw_document_id": raw_id,
                    "source": src,
                    "kaynak": "arsiv",
                    "birim_adi": item.get("court", ""),
                    "esas_no": item.get("esas_no", ""),
                    "karar_no": item.get("karar_no", ""),
                    "karar_tarihi": item.get("karar_tarihi", ""),
                    "snippet": item.get("snippet", ""),
                    "score": item.get("score"),
                    "official_url": urls.get("primary", ""),
                    "urls": urls,
                }
            )
        return {
            "decisions": normalized,
            "total": len(normalized),
            "page": data.get("page", page),
            "has_more": bool(data.get("has_more", False)),
            "elapsed_ms": data.get("elapsed_ms"),
            "kaynak": "arsiv",
            **({"warnings": data["warnings"]} if data.get("warnings") else {}),
        }

    async def get_decision(
        self,
        source: str,
        document_id: str,
        *,
        page: int = 1,
        page_size: int = 5000,
    ) -> dict[str, Any]:
        url, key = self._credentials()
        if not url:
            return {"error": "archive_not_configured"}
        safe_src = quote(source, safe="")
        safe_id = quote(document_id, safe="")
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(
                    f"{url}/v1/decision/{safe_src}/{safe_id}",
                    params={"page": page, "page_size": page_size},
                    headers=self._headers(key),
                )
                if resp.status_code == 404:
                    return {"error": "not_found"}
                if resp.status_code == 401:
                    return {"error": "archive_unauthorized"}
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            return {"error": f"archive_error: {exc}"}

        urls = data.get("urls") or {}
        return {
            "document_id": make_archive_id(data.get("source", source), data.get("document_id", document_id)),
            "raw_document_id": data.get("document_id", document_id),
            "source": data.get("source", source),
            "kaynak": "arsiv",
            "birim_adi": data.get("court", ""),
            "esas_no": data.get("esas_no", ""),
            "karar_no": data.get("karar_no", ""),
            "karar_tarihi": data.get("karar_tarihi", ""),
            "page": data.get("page", page),
            "total_pages": data.get("total_pages", 1),
            "has_more": bool(data.get("has_more", False)),
            "content": data.get("text", ""),
            "official_url": urls.get("primary", ""),
            "urls": urls,
        }
