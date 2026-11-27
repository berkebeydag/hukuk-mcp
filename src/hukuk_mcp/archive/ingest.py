"""Version-pinned, resumable Parquet -> SQLite FTS5 + zlib archive importer."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

from hukuk_mcp.archive.manifest import (
    DATASET_REVISION,
    DATASET_REPO,
    ShardSpec,
    db_filename_for_source,
    filter_shards,
    shard_url,
)
from hukuk_mcp.archive.schema import (
    CHUNK_SIZE_DEFAULT,
    create_secondary_indexes,
    db_status,
    init_db,
    open_db,
    pack_chunk,
)
from hukuk_mcp.archive.text_util import tr_fold

_PARQUET_COLUMNS = (
    "id",
    "source",
    "document_id",
    "court",
    "esas_no",
    "karar_no",
    "karar_tarihi",
    "year",
    "month",
    "text",
    "text_len",
    "masked_count",
    "raw_sha256",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def peak_rss_mib() -> float:
    """Return process peak RSS in MiB on Linux/macOS/Windows."""
    try:
        import resource  # type: ignore

        max_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
        return round(max_rss / divisor, 2)
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class _MemCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _MemCounters()
            counters.cb = ctypes.sizeof(_MemCounters)
            proc = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(
                proc, ctypes.byref(counters), counters.cb
            ):
                return round(counters.PeakWorkingSetSize / (1024 * 1024), 2)
        except Exception:
            pass
    return 0.0


def iter_parquet_batches(
    parquet_path: Path | str, batch_size: int = 1024
) -> Iterator[list[tuple[Any, ...]]]:
    """Stream rows as 13-tuples using pyarrow first, falling back to duckdb."""
    path = Path(parquet_path)
    cols = list(_PARQUET_COLUMNS)
    try:
        import pyarrow.parquet as pq  # type: ignore

        pf = pq.ParquetFile(str(path))
        for record_batch in pf.iter_batches(batch_size=batch_size, columns=cols):
            col_lists = [record_batch.column(i).to_pylist() for i in range(len(cols))]
            if col_lists and col_lists[0]:
                yield list(zip(*col_lists))
        return
    except ImportError:
        pass

    try:
        import duckdb  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Parquet okumak için 'pyarrow' veya 'duckdb' kurulu olmalıdır."
        ) from exc

    con = duckdb.connect(":memory:")
    try:
        try:
            con.execute("SET memory_limit='256MB'")
            con.execute("SET threads=1")
        except Exception:
            pass
        col_sql = ", ".join(cols)
        cur = con.execute(f"SELECT {col_sql} FROM read_parquet(?)", [str(path)])
        while True:
            rows = cur.fetchmany(batch_size)
            if not rows:
                break
            yield rows
    finally:
        con.close()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(1024 * 1024)
            if not buf:
                break
            digest.update(buf)
    return digest.hexdigest()


def download_shard(
    shard: ShardSpec,
    download_dir: Path | str,
    *,
    proxy_url: str | None = None,
    timeout: float = 120.0,
) -> Path:
    """Download a pinned shard with Range resume and exact size/SHA-256 check."""
    dest = Path(download_dir) / shard.path
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size == shard.size_bytes:
        if _sha256_file(dest) == shard.sha256:
            return dest
        dest.unlink()

    part = dest.with_suffix(dest.suffix + ".part")
    existing = part.stat().st_size if part.exists() else 0
    if existing > shard.size_bytes:
        part.unlink()
        existing = 0

    handlers: list[Any] = []
    if proxy_url:
        handlers.append(
            urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
        )
    opener = urllib.request.build_opener(*handlers)

    url = shard_url(shard)
    if existing < shard.size_bytes:
        headers = {"User-Agent": "hukuk-mcp-archive/0.1"}
        if existing > 0:
            headers["Range"] = f"bytes={existing}-"
        req = urllib.request.Request(url, headers=headers)
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                mode = "ab" if (existing > 0 and status == 206) else "wb"
                with part.open(mode) as out:
                    while True:
                        chunk = resp.read(1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and existing == shard.size_bytes:
                pass
            else:
                raise

    got_size = part.stat().st_size
    if got_size != shard.size_bytes:
        raise ValueError(
            f"İndirme boyutu uyuşmuyor ({shard.path}): {got_size} != {shard.size_bytes}"
        )
    got_sha = _sha256_file(part)
    if got_sha != shard.sha256:
        part.unlink()
        raise ValueError(
            f"SHA-256 doğrulaması başarısız ({shard.path}): {got_sha} != {shard.sha256}"
        )
    os.replace(part, dest)
    return dest


def _norm_row(row: Any) -> tuple[Any, ...]:
    if isinstance(row, dict):
        return tuple(row.get(col) for col in _PARQUET_COLUMNS)
    return tuple(row)


def _fetch_existing_uids(conn: sqlite3.Connection, uids: Sequence[str]) -> set[str]:
    if not uids:
        return set()
    existing: set[str] = set()
    step = 500
    for i in range(0, len(uids), step):
        sub = uids[i : i + step]
        placeholders = ",".join("?" for _ in sub)
        rows = conn.execute(
            f"SELECT uid FROM decisions WHERE uid IN ({placeholders})", sub
        ).fetchall()
        existing.update(r[0] for r in rows)
    return existing


def ingest_row_batches(
    conn: sqlite3.Connection,
    *,
    shard_path: str,
    source: str,
    batches: Iterable[Sequence[Any]],
    dataset_repo: str = DATASET_REPO,
    dataset_revision: str = DATASET_REVISION,
    sha256: str = "",
    total_rows: int | None = None,
    chunk_size: int = CHUNK_SIZE_DEFAULT,
    max_rows: int | None = None,
) -> dict[str, Any]:
    """Ingest streamed row batches into SQLite atomically with checkpoint resume."""
    init_db(conn)
    t0 = time.perf_counter()

    state_row = conn.execute(
        "SELECT status, rows_loaded, total_rows, last_row_idx, started_at "
        "FROM ingest_state WHERE shard_path = ?",
        (shard_path,),
    ).fetchone()
    if state_row and state_row[0] == "done":
        return {
            "shard_path": shard_path,
            "source": source,
            "skipped": True,
            "status": "done",
            "rows_added": 0,
            "rows_loaded": int(state_row[1]),
            "total_rows": state_row[2],
            "last_row_idx": int(state_row[3]),
            "elapsed_sec": 0.0,
        }

    started_at = state_row[4] if state_row else _utc_now_iso()
    rows_loaded = int(state_row[1]) if state_row else 0
    last_row_idx = int(state_row[3]) if state_row else -1

    with conn:
        conn.execute(
            """
            INSERT INTO ingest_state (
                shard_path, dataset_repo, dataset_revision, source, status,
                rows_loaded, total_rows, last_row_idx, sha256, started_at, completed_at
            ) VALUES (?, ?, ?, ?, 'in_progress', ?, ?, ?, ?, ?, NULL)
            ON CONFLICT(shard_path) DO UPDATE SET
                status = 'in_progress',
                dataset_repo = excluded.dataset_repo,
                dataset_revision = excluded.dataset_revision,
                sha256 = COALESCE(NULLIF(excluded.sha256, ''), ingest_state.sha256)
            """,
            (
                shard_path,
                dataset_repo,
                dataset_revision,
                source,
                rows_loaded,
                total_rows,
                last_row_idx,
                sha256,
                started_at,
            ),
        )

    rows_added = 0
    raw_text_bytes = 0
    compressed_text_bytes = 0
    truncated = False
    row_idx = -1

    for raw_batch in batches:
        pending: list[tuple[int, tuple[Any, ...]]] = []
        for raw_row in raw_batch:
            row_idx += 1
            if row_idx <= last_row_idx:
                continue
            if max_rows is not None and rows_added >= max_rows:
                truncated = True
                break
            pending.append((row_idx, _norm_row(raw_row)))
            if max_rows is not None and rows_added + len(pending) >= max_rows:
                truncated = True
                break
        if pending:
            uids = [str(item[1][0]) for item in pending]
            existing = _fetch_existing_uids(conn, uids)
            to_insert = [item for item in pending if str(item[1][0]) not in existing]
            batch_last_idx = pending[-1][0]

            with conn:
                for start in range(0, len(to_insert), chunk_size):
                    group = to_insert[start : start + chunk_size]
                    texts = [str(r[9] or "") for _, r in group]
                    blob, raw_bytes = pack_chunk(texts)
                    cur = conn.execute(
                        "INSERT INTO text_chunks (doc_count, raw_bytes, blob) VALUES (?, ?, ?)",
                        (len(group), raw_bytes, sqlite3.Binary(blob)),
                    )
                    chunk_id = int(cur.lastrowid)
                    raw_text_bytes += raw_bytes
                    compressed_text_bytes += len(blob)

                    for c_idx, (_, r) in enumerate(group):
                        (
                            uid,
                            row_src,
                            document_id,
                            court,
                            esas_no,
                            karar_no,
                            karar_tarihi,
                            year,
                            month,
                            text,
                            text_len,
                            masked_count,
                            raw_sha256,
                        ) = r
                        court_str = str(court or "")
                        court_folded = tr_fold(court_str)
                        body_folded = tr_fold(str(text or ""))
                        d_cur = conn.execute(
                            """
                            INSERT INTO decisions (
                                uid, source, document_id, court, court_norm,
                                esas_no, karar_no, karar_tarihi, year, month,
                                text_len, masked_count, raw_sha256, chunk_id, chunk_idx
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                str(uid),
                                str(row_src or source),
                                str(document_id),
                                court_str,
                                court_folded,
                                str(esas_no or ""),
                                str(karar_no or ""),
                                str(karar_tarihi or ""),
                                int(year) if year is not None else None,
                                int(month) if month is not None else None,
                                int(text_len) if text_len is not None else len(str(text or "")),
                                int(masked_count) if masked_count is not None else 0,
                                str(raw_sha256 or ""),
                                chunk_id,
                                c_idx,
                            ),
                        )
                        dec_rowid = int(d_cur.lastrowid)
                        conn.execute(
                            "INSERT INTO search (rowid, court, body) VALUES (?, ?, ?)",
                            (dec_rowid, court_folded, body_folded),
                        )

                rows_added += len(to_insert)
                rows_loaded += len(to_insert)
                last_row_idx = batch_last_idx
                conn.execute(
                    """
                    UPDATE ingest_state
                    SET rows_loaded = ?, last_row_idx = ?, status = 'in_progress'
                    WHERE shard_path = ?
                    """,
                    (rows_loaded, last_row_idx, shard_path),
                )
        if truncated:
            break

    final_status = "in_progress" if truncated else "done"
    final_total = total_rows if total_rows is not None else (None if truncated else last_row_idx + 1)
    completed_at = None if truncated else _utc_now_iso()
    with conn:
        conn.execute(
            """
            UPDATE ingest_state
            SET status = ?, total_rows = COALESCE(?, total_rows), completed_at = ?
            WHERE shard_path = ?
            """,
            (final_status, final_total, completed_at, shard_path),
        )

    elapsed = max(time.perf_counter() - t0, 1e-6)
    return {
        "shard_path": shard_path,
        "source": source,
        "skipped": False,
        "status": final_status,
        "rows_added": rows_added,
        "rows_loaded": rows_loaded,
        "total_rows": final_total,
        "last_row_idx": last_row_idx,
        "elapsed_sec": round(elapsed, 3),
        "rows_per_sec": round(rows_added / elapsed, 1),
        "raw_text_bytes": raw_text_bytes,
        "compressed_text_bytes": compressed_text_bytes,
        "compression_ratio": (
            round(raw_text_bytes / compressed_text_bytes, 2)
            if compressed_text_bytes
            else 0.0
        ),
        "peak_rss_mib": peak_rss_mib(),
    }


def _detect_source_from_parquet(parquet_path: Path) -> str:
    for batch in iter_parquet_batches(parquet_path, batch_size=1):
        if batch:
            src = str(batch[0][1] or "").strip().lower()
            if src:
                return src
        break
    return "yargitay"


def _resolve_db_path(out_dir: Path, source: str) -> Path:
    if out_dir.suffix.lower() == ".sqlite":
        return out_dir
    return out_dir / db_filename_for_source(source)


def ingest_parquet_file(
    parquet_path: Path | str,
    *,
    out_dir: Path | str,
    shard_path: str | None = None,
    source: str | None = None,
    sha256: str = "",
    batch_size: int = 1024,
    chunk_size: int = CHUNK_SIZE_DEFAULT,
    max_rows: int | None = None,
    cache_kib: int = 32768,
    create_indexes: bool = True,
) -> dict[str, Any]:
    """Ingest a local Parquet file into the appropriate SQLite archive DB."""
    p_path = Path(parquet_path)
    src = (source or _detect_source_from_parquet(p_path)).strip().lower()
    s_path = shard_path or p_path.name
    db_path = _resolve_db_path(Path(out_dir), src)

    conn = open_db(db_path, read_only=False, cache_kib=cache_kib)
    try:
        batches = iter_parquet_batches(p_path, batch_size=batch_size)
        stats = ingest_row_batches(
            conn,
            shard_path=s_path,
            source=src,
            batches=batches,
            sha256=sha256,
            chunk_size=chunk_size,
            max_rows=max_rows,
        )
        if create_indexes:
            create_secondary_indexes(conn)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()

    stats["db_path"] = str(db_path.resolve())
    stats["db_size_bytes"] = db_path.stat().st_size if db_path.exists() else 0
    return stats


def _print_status(out_dir: Path) -> dict[str, Any]:
    if out_dir.suffix.lower() == ".sqlite":
        targets = [out_dir] if out_dir.exists() else []
    else:
        targets = sorted(out_dir.glob("*.sqlite")) if out_dir.exists() else []
    databases: dict[str, Any] = {}
    for db_file in targets:
        conn = open_db(db_file, read_only=True, cache_kib=8192)
        try:
            info = db_status(conn)
        finally:
            conn.close()
        info["db_size_bytes"] = db_file.stat().st_size
        databases[db_file.name] = info
    return {"out_dir": str(out_dir), "databases": databases}


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Hukuk MCP sürüm sabitli, kaldığı yerden devam eden Parquet -> SQLite FTS5 aktarıcı"
    )
    parser.add_argument("--out-dir", required=True, help="SQLite çıktı klasörü veya .sqlite yolu")
    parser.add_argument("--local-file", default="", help="Doğrudan aktarılacak yerel Parquet dosyası")
    parser.add_argument("--shard-name", default="", help="--local-file için manifest/checkpoint adı")
    parser.add_argument("--source", default="", help="--local-file için kaynak (yargitay/danistay/emsal/aym_norm/aym_bb)")
    parser.add_argument("--sources", default="", help="Virgüllü kaynak listesi veya 'all'")
    parser.add_argument("--shards", default="", help="Virgüllü tam shard yolu listesi")
    parser.add_argument("--download-dir", default="", help="İndirilen Parquet dosyaları klasörü")
    parser.add_argument("--proxy-url", default="", help="İsteğe bağlı HTTP/HTTPS proxy URL")
    parser.add_argument("--delete-after-ingest", action="store_true", help="Tamamlanan shard Parquet dosyasını sil")
    parser.add_argument("--batch-size", type=int, default=1024, help="Parquet okuma ve işlem batch boyutu")
    parser.add_argument("--chunk-size", type=int, default=CHUNK_SIZE_DEFAULT, help="zlib blok başına karar sayısı")
    parser.add_argument("--max-rows", type=int, default=0, help="Test/kademeli yük için azami yeni satır (0=sınırsız)")
    parser.add_argument("--cache-kib", type=int, default=32768, help="SQLite cache_size (KiB)")
    parser.add_argument("--no-indexes", action="store_true", help="Sonunda B-tree indeksleri kurma")
    parser.add_argument("--status", action="store_true", help="Mevcut SQLite dosyalarının aktarım durumunu yazdır")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    out_dir = Path(args.out_dir)

    if args.status:
        print(json.dumps(_print_status(out_dir), ensure_ascii=False, indent=2))
        return 0

    max_rows = args.max_rows if args.max_rows > 0 else None
    create_idx = not args.no_indexes

    if args.local_file:
        res = ingest_parquet_file(
            Path(args.local_file),
            out_dir=out_dir,
            shard_path=args.shard_name or None,
            source=args.source or None,
            batch_size=args.batch_size,
            chunk_size=args.chunk_size,
            max_rows=max_rows,
            cache_kib=args.cache_kib,
            create_indexes=create_idx,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    src_list = [s for s in args.sources.split(",") if s.strip()] if args.sources else None
    shard_list = [s for s in args.shards.split(",") if s.strip()] if args.shards else None
    selected = filter_shards(sources=src_list, shard_paths=shard_list)
    if not selected:
        print(json.dumps({"error": "Seçilen filtreye uygun shard yok."}, ensure_ascii=False))
        return 1

    dl_dir = Path(args.download_dir) if args.download_dir else (out_dir / "_downloads")
    results: list[dict[str, Any]] = []
    remaining = max_rows

    for shard in selected:
        db_path = _resolve_db_path(out_dir, shard.source)
        if db_path.exists():
            check_conn = open_db(db_path, read_only=False, cache_kib=4096)
            try:
                init_db(check_conn)
                row = check_conn.execute(
                    "SELECT status, rows_loaded, total_rows, last_row_idx FROM ingest_state WHERE shard_path = ?",
                    (shard.path,),
                ).fetchone()
            finally:
                check_conn.close()
            if row and row[0] == "done":
                results.append(
                    {
                        "shard_path": shard.path,
                        "source": shard.source,
                        "skipped": True,
                        "status": "done",
                        "rows_loaded": int(row[1]),
                        "total_rows": row[2],
                        "db_path": str(db_path.resolve()),
                    }
                )
                continue

        local_pq = download_shard(
            shard,
            dl_dir,
            proxy_url=args.proxy_url or None,
        )
        res = ingest_parquet_file(
            local_pq,
            out_dir=out_dir,
            shard_path=shard.path,
            source=shard.source,
            sha256=shard.sha256,
            batch_size=args.batch_size,
            chunk_size=args.chunk_size,
            max_rows=remaining,
            cache_kib=args.cache_kib,
            create_indexes=create_idx,
        )
        results.append(res)
        if args.delete_after_ingest and res.get("status") == "done" and local_pq.exists():
            local_pq.unlink()
        if remaining is not None:
            remaining = max(0, remaining - int(res.get("rows_added", 0)))
            if remaining == 0:
                break

    print(
        json.dumps(
            {
                "dataset_repo": DATASET_REPO,
                "dataset_revision": DATASET_REVISION,
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
