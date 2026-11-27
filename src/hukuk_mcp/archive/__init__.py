"""Yerel/bulut toplu emsal arşivi modülleri (Python 3.9+ uyumlu)."""

from __future__ import annotations

from hukuk_mcp.archive.manifest import (
    DATASET_REVISION,
    DATASET_REPO,
    SHARDS,
    ShardSpec,
    db_filename_for_source,
    filter_shards,
    manifest_summary,
    shard_url,
)
from hukuk_mcp.archive.schema import (
    CHUNK_SIZE_DEFAULT,
    create_secondary_indexes,
    db_status,
    get_decision_by_rowid,
    get_decision_by_uid,
    init_db,
    open_db,
    pack_chunk,
    unpack_chunk_item,
)
from hukuk_mcp.archive.text_util import fold_fts_query, official_urls, tr_fold

__all__ = [
    "CHUNK_SIZE_DEFAULT",
    "DATASET_REPO",
    "DATASET_REVISION",
    "SHARDS",
    "ShardSpec",
    "create_secondary_indexes",
    "db_filename_for_source",
    "db_status",
    "filter_shards",
    "fold_fts_query",
    "get_decision_by_rowid",
    "get_decision_by_uid",
    "init_db",
    "manifest_summary",
    "official_urls",
    "open_db",
    "pack_chunk",
    "shard_url",
    "tr_fold",
    "unpack_chunk_item",
]
