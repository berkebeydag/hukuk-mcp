"""SQLite FTS5 + zlib chunk archive schema and helpers (Python 3.9+ stdlib only)."""

from __future__ import annotations

import sqlite3
import struct
import zlib
from pathlib import Path
from typing import Any, Sequence

from hukuk_mcp.archive.text_util import official_urls

CHUNK_SIZE_DEFAULT = 64
_LEN_STRUCT = struct.Struct("<I")


def pack_chunk(texts: Sequence[str], level: int = 6) -> tuple[bytes, int]:
    """Concatenate UTF-8 texts with uint32 length headers and zlib-compress."""
    parts: list[bytes] = []
    raw_bytes = 0
    for text in texts:
        encoded = (text or "").encode("utf-8")
        parts.append(_LEN_STRUCT.pack(len(encoded)))
        parts.append(encoded)
        raw_bytes += len(encoded)
    raw = b"".join(parts)
    return zlib.compress(raw, level), raw_bytes


def unpack_chunk_item(blob: bytes, idx: int) -> str:
    """Decompress a zlib chunk blob and extract item at 0-based index idx."""
    if idx < 0:
        raise IndexError(f"Geçersiz parça indeksi: {idx}")
    raw = zlib.decompress(blob)
    offset = 0
    cur = 0
    total = len(raw)
    while offset + _LEN_STRUCT.size <= total:
        (length,) = _LEN_STRUCT.unpack_from(raw, offset)
        offset += _LEN_STRUCT.size
        end = offset + length
        if end > total:
            raise ValueError("Bozuk metin bloğu: uzunluk sınırı aşıyor")
        if cur == idx:
            return raw[offset:end].decode("utf-8")
        offset = end
        cur += 1
    raise IndexError(f"Parça indeksi sınır dışında: {idx} (toplam {cur})")


def open_db(
    path: Path | str,
    *,
    read_only: bool = False,
    cache_kib: int = 32768,
) -> sqlite3.Connection:
    """Open SQLite connection configured for low-RAM Micro operation."""
    db_path = Path(path)
    if read_only:
        conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
        conn.execute("PRAGMA query_only=ON")
        conn.execute(f"PRAGMA cache_size=-{int(cache_kib)}")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA mmap_size=0")
        return conn

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=FILE")
    conn.execute(f"PRAGMA cache_size=-{int(cache_kib)}")
    conn.execute("PRAGMA mmap_size=0")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Create archive tables and contentless Turkish-folded FTS5 index."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS ingest_state (
            shard_path TEXT PRIMARY KEY,
            dataset_repo TEXT NOT NULL,
            dataset_revision TEXT NOT NULL,
            source TEXT NOT NULL,
            status TEXT NOT NULL,
            rows_loaded INTEGER NOT NULL DEFAULT 0,
            total_rows INTEGER,
            last_row_idx INTEGER NOT NULL DEFAULT -1,
            sha256 TEXT,
            started_at TEXT NOT NULL,
            completed_at TEXT
        );

        CREATE TABLE IF NOT EXISTS text_chunks (
            chunk_id INTEGER PRIMARY KEY,
            doc_count INTEGER NOT NULL,
            raw_bytes INTEGER NOT NULL,
            blob BLOB NOT NULL
        );

        CREATE TABLE IF NOT EXISTS decisions (
            rowid INTEGER PRIMARY KEY,
            uid TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL,
            document_id TEXT NOT NULL,
            court TEXT,
            court_norm TEXT,
            esas_no TEXT,
            karar_no TEXT,
            karar_tarihi TEXT,
            year INTEGER,
            month INTEGER,
            text_len INTEGER,
            masked_count INTEGER,
            raw_sha256 TEXT,
            chunk_id INTEGER NOT NULL,
            chunk_idx INTEGER NOT NULL
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
            court,
            body,
            content='',
            tokenize='unicode61 remove_diacritics 0'
        );
        """
    )


def create_secondary_indexes(conn: sqlite3.Connection) -> None:
    """Create B-tree filter indexes after bulk ingestion."""
    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_decisions_esas ON decisions(esas_no);
        CREATE INDEX IF NOT EXISTS idx_decisions_karar ON decisions(karar_no);
        CREATE INDEX IF NOT EXISTS idx_decisions_source_date ON decisions(source, karar_tarihi);
        CREATE INDEX IF NOT EXISTS idx_decisions_court_norm ON decisions(court_norm);
        """
    )


def _row_to_decision(conn: sqlite3.Connection, row: tuple[Any, ...]) -> dict[str, Any]:
    (
        rowid,
        uid,
        source,
        document_id,
        court,
        court_norm,
        esas_no,
        karar_no,
        karar_tarihi,
        year,
        month,
        text_len,
        masked_count,
        raw_sha256,
        chunk_id,
        chunk_idx,
    ) = row
    chunk_row = conn.execute(
        "SELECT blob FROM text_chunks WHERE chunk_id = ?", (chunk_id,)
    ).fetchone()
    if not chunk_row:
        raise KeyError(f"Metin bloğu bulunamadı: chunk_id={chunk_id}")
    text = unpack_chunk_item(chunk_row[0], chunk_idx)
    return {
        "rowid": rowid,
        "uid": uid,
        "source": source,
        "document_id": document_id,
        "court": court or "",
        "court_norm": court_norm or "",
        "esas_no": esas_no or "",
        "karar_no": karar_no or "",
        "karar_tarihi": karar_tarihi or "",
        "year": year,
        "month": month,
        "text_len": text_len,
        "masked_count": masked_count,
        "raw_sha256": raw_sha256 or "",
        "text": text,
        "urls": official_urls(source, document_id),
    }


_DECISION_COLS = (
    "rowid, uid, source, document_id, court, court_norm, esas_no, karar_no, "
    "karar_tarihi, year, month, text_len, masked_count, raw_sha256, chunk_id, chunk_idx"
)


def get_decision_by_uid(conn: sqlite3.Connection, uid: str) -> dict[str, Any] | None:
    """Fetch decision metadata, decompressed full text, and official URLs by uid."""
    row = conn.execute(
        f"SELECT {_DECISION_COLS} FROM decisions WHERE uid = ?", (uid,)
    ).fetchone()
    if not row:
        return None
    return _row_to_decision(conn, row)


def get_decision_by_rowid(conn: sqlite3.Connection, rowid: int) -> dict[str, Any] | None:
    """Fetch decision metadata, decompressed full text, and official URLs by rowid."""
    row = conn.execute(
        f"SELECT {_DECISION_COLS} FROM decisions WHERE rowid = ?", (rowid,)
    ).fetchone()
    if not row:
        return None
    return _row_to_decision(conn, row)


def db_status(conn: sqlite3.Connection) -> dict[str, Any]:
    """Summarize decisions, compressed chunks, and per-shard ingest state."""
    dec_count = conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
    chunk_stats = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(doc_count), 0), COALESCE(SUM(raw_bytes), 0), "
        "COALESCE(SUM(LENGTH(blob)), 0) FROM text_chunks"
    ).fetchone()
    states = []
    for row in conn.execute(
        "SELECT shard_path, dataset_revision, source, status, rows_loaded, total_rows, "
        "last_row_idx, started_at, completed_at FROM ingest_state ORDER BY shard_path"
    ).fetchall():
        states.append(
            {
                "shard_path": row[0],
                "dataset_revision": row[1],
                "source": row[2],
                "status": row[3],
                "rows_loaded": row[4],
                "total_rows": row[5],
                "last_row_idx": row[6],
                "started_at": row[7],
                "completed_at": row[8],
            }
        )
    raw_bytes = int(chunk_stats[2] or 0)
    comp_bytes = int(chunk_stats[3] or 0)
    return {
        "decisions": int(dec_count or 0),
        "chunks": int(chunk_stats[0] or 0),
        "chunk_docs": int(chunk_stats[1] or 0),
        "raw_text_bytes": raw_bytes,
        "compressed_text_bytes": comp_bytes,
        "compression_ratio": round(raw_bytes / comp_bytes, 2) if comp_bytes else 0.0,
        "shards": states,
    }
