"""Low-RAM read-only HTTP search API for the SQLite FTS5 + zlib legal archive.

Designed to run on 1 GB RAM (Oracle Always Free Micro) using Python 3.9+ stdlib only.
"""

from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from hukuk_mcp.archive.schema import open_db, unpack_chunk_item
from hukuk_mcp.archive.text_util import fold_fts_query, official_urls, tr_fold

log = logging.getLogger("hukuk_mcp.archive.api")

SOURCE_TO_DB: dict[str, str] = {
    "yargitay": "yargitay.sqlite",
    "danistay": "danistay.sqlite",
    "emsal": "emsal.sqlite",
    "aym": "aym.sqlite",
    "aym_bb": "aym.sqlite",
    "aym_norm": "aym.sqlite",
}

DEFAULT_SOURCES = ("yargitay", "danistay", "emsal", "aym")
_MAX_LIMIT = 50
_DEFAULT_LIMIT = 10
_DEFAULT_PAGE_SIZE = 5000
_MAX_PAGE_SIZE = 20000
_SNIPPET_LEN = 260
_TERM_RE = re.compile(r"[a-zçğıöşü0-9]{2,}", re.IGNORECASE)


def _extract_snippet(text: str, query: str, max_len: int = _SNIPPET_LEN) -> str:
    if not text:
        return ""
    clean = " ".join(text.split())
    if len(clean) <= max_len:
        return clean
    folded = tr_fold(clean)
    terms = [tr_fold(t) for t in _TERM_RE.findall(query or "") if len(t) >= 3]
    pos = -1
    for term in terms:
        idx = folded.find(term)
        if idx != -1 and (pos == -1 or idx < pos):
            pos = idx
    if pos == -1:
        return clean[:max_len].rstrip() + "..."
    start = max(0, pos - max_len // 3)
    end = min(len(clean), start + max_len)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(clean) else ""
    return f"{prefix}{clean[start:end].strip()}{suffix}"


def _parse_int(value: str | None, default: int, *, min_val: int, max_val: int) -> int:
    if not value:
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return max(min_val, min(max_val, parsed))


class ArchiveStore:
    """Thread-safe, read-only manager for the sharded SQLite archive databases."""

    def __init__(
        self,
        db_dir: Path | str,
        *,
        cache_kib: int = 8192,
        query_timeout_sec: float = 5.0,
    ) -> None:
        self.db_dir = Path(db_dir)
        self.cache_kib = int(cache_kib)
        self.query_timeout_sec = float(query_timeout_sec)
        self._local = threading.local()
        self._health_cache: dict[str, Any] | None = None
        self._health_lock = threading.Lock()
        self._available_dbs: dict[str, Path] = {}
        for db_name in sorted(set(SOURCE_TO_DB.values())):
            path = self.db_dir / db_name
            if path.is_file():
                self._available_dbs[db_name] = path

    def _get_conn(self, db_name: str) -> sqlite3.Connection:
        conns: dict[str, sqlite3.Connection] = getattr(self._local, "conns", None)
        if conns is None:
            conns = {}
            self._local.conns = conns
        conn = conns.get(db_name)
        if conn is None:
            path = self._available_dbs[db_name]
            conn = open_db(path, read_only=True, cache_kib=self.cache_kib)
            conns[db_name] = conn
        return conn

    def _with_timeout(self, conn: sqlite3.Connection) -> float:
        deadline = time.monotonic() + self.query_timeout_sec

        def _handler() -> int:
            return 1 if time.monotonic() > deadline else 0

        conn.set_progress_handler(_handler, 10000)
        return deadline

    @staticmethod
    def _clear_timeout(conn: sqlite3.Connection) -> None:
        conn.set_progress_handler(None, 0)

    def health(self) -> dict[str, Any]:
        with self._health_lock:
            if self._health_cache is not None:
                return self._health_cache
            dbs: dict[str, Any] = {}
            total = 0
            for db_name, path in self._available_dbs.items():
                conn = self._get_conn(db_name)
                count = int(conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0])
                dbs[db_name] = {
                    "decisions": count,
                    "size_mb": round(path.stat().st_size / (1024 * 1024), 1),
                }
                total += count
            self._health_cache = {
                "status": "ok",
                "total_decisions": total,
                "databases": dbs,
            }
            return self._health_cache

    def _resolve_targets(self, sources: list[str] | None) -> list[tuple[str, str | None]]:
        """Map requested source names to (db_name, optional exact source filter)."""
        req = [s.strip().lower() for s in (sources or DEFAULT_SOURCES) if s and s.strip()]
        if not req:
            req = list(DEFAULT_SOURCES)
        seen: dict[str, set[str] | None] = {}
        for src in req:
            db_name = SOURCE_TO_DB.get(src)
            if not db_name or db_name not in self._available_dbs:
                continue
            if src in ("aym_bb", "aym_norm"):
                if db_name not in seen:
                    seen[db_name] = {src}
                elif seen[db_name] is not None:
                    seen[db_name].add(src)
            else:
                seen[db_name] = None
        targets: list[tuple[str, str | None]] = []
        for db_name, exact_set in seen.items():
            if exact_set is None or len(exact_set) > 1:
                targets.append((db_name, None))
            else:
                targets.append((db_name, next(iter(exact_set))))
        return targets

    def search(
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
        limit: int = _DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        folded_q = fold_fts_query(q)
        court_fold = tr_fold(court.strip()) if court else ""
        esas_clean = esas_no.strip()
        karar_clean = karar_no.strip()

        if not folded_q and not esas_clean and not karar_clean and not court_fold:
            return {
                "error": "En az bir arama kriteri (q, esas_no, karar_no veya court) gerekli.",
                "decisions": [],
                "total": 0,
                "page": page,
            }

        targets = self._resolve_targets(sources)
        if not targets:
            return {
                "decisions": [],
                "total": 0,
                "page": page,
                "limit": limit,
                "elapsed_ms": round((time.monotonic() - t0) * 1000, 1),
            }

        # Fetch enough candidates per DB to support pagination across shards
        per_db_limit = min(page * limit + 5, 250)
        all_rows: list[tuple[float, dict[str, Any]]] = []
        warnings: list[str] = []

        for db_name, exact_source in targets:
            conn = self._get_conn(db_name)
            try:
                self._with_timeout(conn)
                rows = self._query_db(
                    conn,
                    folded_q=folded_q,
                    raw_q=q,
                    exact_source=exact_source,
                    court_fold=court_fold,
                    year_from=year_from,
                    year_to=year_to,
                    esas_no=esas_clean,
                    karar_no=karar_clean,
                    limit=per_db_limit,
                )
                all_rows.extend(rows)
            except sqlite3.OperationalError as exc:
                msg = str(exc)
                if "interrupted" in msg.lower():
                    warnings.append(f"{db_name}: sorgu zaman aşımı ({self.query_timeout_sec}s)")
                else:
                    warnings.append(f"{db_name}: {msg}")
            finally:
                self._clear_timeout(conn)

        # Sort: lower BM25 is better (more negative); fallback to newer year
        all_rows.sort(key=lambda item: (item[0], -(item[1].get("year") or 0)))

        offset = (page - 1) * limit
        page_items = [item[1] for item in all_rows[offset : offset + limit]]
        has_more = len(all_rows) > offset + limit

        res: dict[str, Any] = {
            "decisions": page_items,
            "count": len(page_items),
            "page": page,
            "limit": limit,
            "has_more": has_more,
            "query_folded": folded_q,
            "elapsed_ms": round((time.monotonic() - t0) * 1000, 1),
        }
        if warnings:
            res["warnings"] = warnings
        return res

    def _query_db(
        self,
        conn: sqlite3.Connection,
        *,
        folded_q: str,
        raw_q: str,
        exact_source: str | None,
        court_fold: str,
        year_from: int | None,
        year_to: int | None,
        esas_no: str,
        karar_no: str,
        limit: int,
    ) -> list[tuple[float, dict[str, Any]]]:
        where: list[str] = []
        params: list[Any] = []

        if exact_source:
            where.append("d.source = ?")
            params.append(exact_source)
        if court_fold:
            where.append("d.court_norm LIKE ?")
            params.append(f"%{court_fold}%")
        if year_from is not None:
            where.append("d.year >= ?")
            params.append(year_from)
        if year_to is not None:
            where.append("d.year <= ?")
            params.append(year_to)
        if esas_no:
            where.append("d.esas_no = ?")
            params.append(esas_no)
        if karar_no:
            where.append("d.karar_no = ?")
            params.append(karar_no)

        if folded_q:
            where_sql = (" AND " + " AND ".join(where)) if where else ""
            sql = (
                "SELECT d.uid, d.source, d.document_id, d.court, d.esas_no, d.karar_no, "
                "d.karar_tarihi, d.year, d.text_len, d.chunk_id, d.chunk_idx, bm25(search) AS score "
                "FROM search JOIN decisions d ON d.rowid = search.rowid "
                f"WHERE search MATCH ?{where_sql} "
                "ORDER BY score LIMIT ?"
            )
            exec_params = [folded_q, *params, limit]
        else:
            where_sql = ("WHERE " + " AND ".join(where)) if where else ""
            sql = (
                "SELECT d.uid, d.source, d.document_id, d.court, d.esas_no, d.karar_no, "
                "d.karar_tarihi, d.year, d.text_len, d.chunk_id, d.chunk_idx, 0.0 AS score "
                f"FROM decisions d {where_sql} "
                "ORDER BY d.karar_tarihi DESC LIMIT ?"
            )
            exec_params = [*params, limit]

        rows = conn.execute(sql, exec_params).fetchall()
        results: list[tuple[float, dict[str, Any]]] = []
        chunk_cache: dict[int, bytes] = {}

        for row in rows:
            (
                uid,
                source,
                document_id,
                court,
                esas,
                karar,
                tarih,
                year,
                text_len,
                chunk_id,
                chunk_idx,
                score,
            ) = row
            blob = chunk_cache.get(chunk_id)
            if blob is None:
                crow = conn.execute(
                    "SELECT blob FROM text_chunks WHERE chunk_id = ?", (chunk_id,)
                ).fetchone()
                blob = crow[0] if crow else b""
                chunk_cache[chunk_id] = blob
            snippet = ""
            if blob:
                try:
                    full_text = unpack_chunk_item(blob, chunk_idx)
                    snippet = _extract_snippet(full_text, raw_q)
                except Exception:
                    snippet = ""
            results.append(
                (
                    float(score or 0.0),
                    {
                        "uid": uid,
                        "source": source,
                        "document_id": document_id,
                        "court": court or "",
                        "esas_no": esas or "",
                        "karar_no": karar or "",
                        "karar_tarihi": tarih or "",
                        "year": year,
                        "text_len": text_len,
                        "score": round(float(score or 0.0), 4),
                        "snippet": snippet,
                        "urls": official_urls(source, document_id),
                    },
                )
            )
        return results

    def get_decision(
        self,
        source: str,
        document_id: str,
        *,
        page: int = 1,
        page_size: int = _DEFAULT_PAGE_SIZE,
    ) -> dict[str, Any] | None:
        src = (source or "").strip().lower()
        db_name = SOURCE_TO_DB.get(src)
        if not db_name or db_name not in self._available_dbs:
            return None
        conn = self._get_conn(db_name)
        uid = f"{src}:{document_id}"
        row = conn.execute(
            "SELECT uid, source, document_id, court, court_norm, esas_no, karar_no, "
            "karar_tarihi, year, month, text_len, chunk_id, chunk_idx "
            "FROM decisions WHERE uid = ?",
            (uid,),
        ).fetchone()
        if not row:
            row = conn.execute(
                "SELECT uid, source, document_id, court, court_norm, esas_no, karar_no, "
                "karar_tarihi, year, month, text_len, chunk_id, chunk_idx "
                "FROM decisions WHERE document_id = ? LIMIT 1",
                (document_id,),
            ).fetchone()
        if not row:
            return None
        (
            r_uid,
            r_source,
            r_doc_id,
            court,
            court_norm,
            esas_no,
            karar_no,
            karar_tarihi,
            year,
            month,
            text_len,
            chunk_id,
            chunk_idx,
        ) = row
        crow = conn.execute(
            "SELECT blob FROM text_chunks WHERE chunk_id = ?", (chunk_id,)
        ).fetchone()
        full_text = unpack_chunk_item(crow[0], chunk_idx) if crow else ""
        total_chars = len(full_text)
        total_pages = max(1, (total_chars + page_size - 1) // page_size)
        safe_page = max(1, min(page, total_pages))
        start = (safe_page - 1) * page_size
        end = start + page_size
        return {
            "uid": r_uid,
            "source": r_source,
            "document_id": r_doc_id,
            "court": court or "",
            "court_norm": court_norm or "",
            "esas_no": esas_no or "",
            "karar_no": karar_no or "",
            "karar_tarihi": karar_tarihi or "",
            "year": year,
            "month": month,
            "text_len": text_len,
            "total_chars": total_chars,
            "page": safe_page,
            "total_pages": total_pages,
            "has_more": safe_page < total_pages,
            "text": full_text[start:end],
            "urls": official_urls(r_source, r_doc_id),
        }


class ArchiveHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        store: ArchiveStore,
        api_key: str,
    ) -> None:
        self.store = store
        self.api_key = api_key
        super().__init__(server_address, ArchiveRequestHandler)


class ArchiveRequestHandler(BaseHTTPRequestHandler):
    server: ArchiveHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        log.info("%s - %s", self.address_string(), format % args)

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, HEAD, DELETE, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Accept, Authorization, X-API-Key, Mcp-Session-Id, MCP-Protocol-Version",
        )
        self.send_header("Access-Control-Expose-Headers", "Mcp-Session-Id")

    def _send_json(
        self, status: int, payload: dict[str, Any], *, extra_headers: dict[str, str] | None = None
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_cors_headers()
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> bytes:
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in te:
            chunks: list[bytes] = []
            total = 0
            while True:
                line = self.rfile.readline().strip()
                if not line:
                    break
                size = int(line.split(b";", 1)[0], 16)
                if size == 0:
                    self.rfile.readline()
                    break
                total += size
                if total > 1024 * 1024:
                    raise ValueError("payload_too_large")
                chunks.append(self.rfile.read(size))
                self.rfile.readline()
            return b"".join(chunks)
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 1024 * 1024:
            raise ValueError("invalid_content_length")
        return self.rfile.read(length)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path in ("/health", "/mcp"):
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self._send_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(HTTPStatus.NOT_FOUND)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path != "/mcp":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            return
        if not self._check_auth():
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _check_auth(self) -> bool:
        expected = self.server.api_key
        if not expected:
            return True
        auth = self.headers.get("Authorization", "")
        token = ""
        if auth.startswith("Bearer "):
            token = auth[7:].strip()
        elif self.headers.get("X-API-Key"):
            token = self.headers.get("X-API-Key", "").strip()
        if not token or not hmac.compare_digest(token, expected):
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
            return False
        return True

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = parse_qs(parsed.query, keep_blank_values=False)

        if path == "/health":
            self._send_json(HTTPStatus.OK, self.server.store.health())
            return

        if path.startswith("/.well-known/"):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            return

        if not self._check_auth():
            return

        if path == "/mcp":
            self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
            self.send_header("Allow", "POST, HEAD, DELETE, OPTIONS")
            self._send_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if path == "/v1/search":
            q = (qs.get("q") or [""])[0]
            sources_raw = (qs.get("sources") or [""])[0]
            sources = [s for s in sources_raw.split(",") if s.strip()] if sources_raw else None
            court = (qs.get("court") or [""])[0]
            esas_no = (qs.get("esas_no") or [""])[0]
            karar_no = (qs.get("karar_no") or [""])[0]
            year_from_raw = (qs.get("year_from") or [None])[0]
            year_to_raw = (qs.get("year_to") or [None])[0]
            year_from = int(year_from_raw) if year_from_raw and year_from_raw.isdigit() else None
            year_to = int(year_to_raw) if year_to_raw and year_to_raw.isdigit() else None
            page = _parse_int((qs.get("page") or [None])[0], 1, min_val=1, max_val=50)
            limit = _parse_int(
                (qs.get("limit") or [None])[0], _DEFAULT_LIMIT, min_val=1, max_val=_MAX_LIMIT
            )
            result = self.server.store.search(
                q=q,
                sources=sources,
                court=court,
                year_from=year_from,
                year_to=year_to,
                esas_no=esas_no,
                karar_no=karar_no,
                page=page,
                limit=limit,
            )
            status = HTTPStatus.BAD_REQUEST if result.get("error") else HTTPStatus.OK
            self._send_json(status, result)
            return

        if path.startswith("/v1/decision/"):
            parts = path[len("/v1/decision/") :].split("/", 1)
            if len(parts) != 2 or not parts[0] or not parts[1]:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_decision_path"})
                return
            source = unquote(parts[0])
            document_id = unquote(parts[1])
            page = _parse_int((qs.get("page") or [None])[0], 1, min_val=1, max_val=500)
            page_size = _parse_int(
                (qs.get("page_size") or [None])[0],
                _DEFAULT_PAGE_SIZE,
                min_val=500,
                max_val=_MAX_PAGE_SIZE,
            )
            doc = self.server.store.get_decision(
                source, document_id, page=page, page_size=page_size
            )
            if doc is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return
            self._send_json(HTTPStatus.OK, doc)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    def _mcp_tools_list(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "search_karar",
                "description": (
                    "11 milyon Türk yargı kararı arşivinde (Yargıtay, Danıştay, UYAP Emsal, AYM) "
                    "hızlı Türkçe tam metin araması yapar. Tam metin için dönen source ve document_id ile get_karar çağır."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "q": {"type": "string", "description": "Türkçe arama sorgusu (tam cümle için tırnak kullan)."},
                        "sources": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Kaynak listesi: yargitay, danistay, emsal, aym, aym_bb, aym_norm.",
                        },
                        "court": {"type": "string", "description": "Daire/mahkeme filtresi (isteğe bağlı)."},
                        "esas_no": {"type": "string", "description": "Esas no, örn. 2024/1184"},
                        "karar_no": {"type": "string", "description": "Karar no, örn. 2024/7078"},
                        "year_from": {"type": "integer", "description": "Başlangıç yılı"},
                        "year_to": {"type": "integer", "description": "Bitiş yılı"},
                        "page": {"type": "integer", "default": 1},
                        "limit": {"type": "integer", "default": 10},
                    },
                    "required": ["q"],
                },
            },
            {
                "name": "get_karar",
                "description": "search_karar sonucundan gelen source ve document_id ile kararın tam metnini (sayfalı) ve resmi URL'sini getirir.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string", "description": "yargitay, danistay, emsal, aym_bb veya aym_norm"},
                        "document_id": {"type": "string", "description": "Karar kimliği (document_id)"},
                        "page": {"type": "integer", "default": 1},
                        "page_size": {"type": "integer", "default": 5000},
                    },
                    "required": ["source", "document_id"],
                },
            },
            {
                "name": "archive_status",
                "description": "Arşivdeki veritabanlarının durumunu ve toplam karar sayılarını döner.",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]

    def _handle_mcp_rpc(self, msg: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
        rpc_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        if method == "notifications/initialized" or (rpc_id is None and method.startswith("notifications/")):
            return HTTPStatus.ACCEPTED, None

        if method == "initialize":
            return HTTPStatus.OK, {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "protocolVersion": params.get("protocolVersion", "2025-03-26"),
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "Hukuk MCP", "version": "0.1.4"},
                    "instructions": (
                        "Türk yargı kararları arşivi (11 milyon karar: Yargıtay, Danıştay, UYAP Emsal, AYM). "
                        "Önce search_karar ile ara, sonra source ve document_id ile get_karar çağır."
                    ),
                },
            }

        if method == "ping":
            return HTTPStatus.OK, {"jsonrpc": "2.0", "id": rpc_id, "result": {}}

        if method == "tools/list":
            return HTTPStatus.OK, {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {"tools": self._mcp_tools_list()},
            }

        if method == "tools/call":
            name = params.get("name", "")
            args = params.get("arguments") or {}
            try:
                if name == "search_karar":
                    res = self.server.store.search(
                        q=str(args.get("q") or ""),
                        sources=args.get("sources"),
                        court=str(args.get("court") or ""),
                        year_from=args.get("year_from"),
                        year_to=args.get("year_to"),
                        esas_no=str(args.get("esas_no") or ""),
                        karar_no=str(args.get("karar_no") or ""),
                        page=max(1, int(args.get("page") or 1)),
                        limit=max(1, min(_MAX_LIMIT, int(args.get("limit") or _DEFAULT_LIMIT))),
                    )
                elif name == "get_karar":
                    src = str(args.get("source") or "")
                    doc_id = str(args.get("document_id") or "")
                    if doc_id.startswith("arsiv:") and ":" in doc_id[6:]:
                        src, doc_id = doc_id[6:].split(":", 1)
                    res = self.server.store.get_decision(
                        src,
                        doc_id,
                        page=max(1, int(args.get("page") or 1)),
                        page_size=max(500, min(_MAX_PAGE_SIZE, int(args.get("page_size") or _DEFAULT_PAGE_SIZE))),
                    ) or {"error": "not_found"}
                elif name == "archive_status":
                    res = self.server.store.health()
                else:
                    return HTTPStatus.OK, {
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                    }
                text = json.dumps(res, ensure_ascii=False, indent=2)
                return HTTPStatus.OK, {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {"content": [{"type": "text", "text": text}], "isError": False},
                }
            except Exception as exc:
                return HTTPStatus.OK, {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                        "isError": True,
                    },
                }

        return HTTPStatus.OK, {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path != "/mcp":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            return
        if not self._check_auth():
            return
        try:
            raw_body = self._read_body()
            payload = json.loads(raw_body.decode("utf-8"))
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        except Exception:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_json"})
            return

        if isinstance(payload, dict):
            session_id = self.headers.get("Mcp-Session-Id") or uuid.uuid4().hex
            status, resp = self._handle_mcp_rpc(payload)
            if resp is None:
                self.send_response(status)
                self._send_cors_headers()
                self.send_header("Mcp-Session-Id", session_id)
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self._send_json(status, resp, extra_headers={"Mcp-Session-Id": session_id})
            return

        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid_rpc_payload"})


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Hukuk MCP read-only archive HTTP API")
    parser.add_argument(
        "--db-dir",
        default=os.environ.get("HUKUK_ARCHIVE_DB_DIR", "/mnt/emsal/db"),
        help="Directory containing *.sqlite archive databases",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("HUKUK_ARCHIVE_HOST", "127.0.0.1"),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("HUKUK_ARCHIVE_PORT", "8787")),
    )
    parser.add_argument(
        "--cache-kib",
        type=int,
        default=int(os.environ.get("HUKUK_ARCHIVE_CACHE_KIB", "8192")),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=float(os.environ.get("HUKUK_ARCHIVE_TIMEOUT", "5.0")),
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    api_key = os.environ.get("HUKUK_ARCHIVE_API_KEY", "").strip()
    if not api_key:
        log.warning("HUKUK_ARCHIVE_API_KEY is not set; running without authentication!")

    store = ArchiveStore(args.db_dir, cache_kib=args.cache_kib, query_timeout_sec=args.timeout)
    health = store.health()
    log.info(
        "Loaded archive: %s decisions across %d DBs in %s",
        health["total_decisions"],
        len(health["databases"]),
        args.db_dir,
    )
    httpd = ArchiveHTTPServer((args.host, args.port), store, api_key)
    log.info("Listening on http://%s:%d", args.host, args.port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
