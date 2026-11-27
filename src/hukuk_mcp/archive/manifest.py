"""Pinned dataset manifest for mrfg/turkish-court-decisions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

DATASET_REPO = "mrfg/turkish-court-decisions"
DATASET_REVISION = "e9062174adcdee8386b94cebd01df7264268e86b"
BASE_RESOLVE_URL = f"https://huggingface.co/datasets/{DATASET_REPO}/resolve/{DATASET_REVISION}"

VALID_SOURCES = ("aym_norm", "aym_bb", "danistay", "emsal", "yargitay")

_DB_FILENAME_BY_SOURCE = {
    "aym_norm": "aym.sqlite",
    "aym_bb": "aym.sqlite",
    "danistay": "danistay.sqlite",
    "emsal": "emsal.sqlite",
    "yargitay": "yargitay.sqlite",
}


@dataclass(frozen=True)
class ShardSpec:
    path: str
    source: str
    size_bytes: int
    sha256: str


SHARDS: tuple[ShardSpec, ...] = (
    ShardSpec(
        path="data/aym_bb/train-00000-of-00001.parquet",
        source="aym_bb",
        size_bytes=77436980,
        sha256="05851fa4febf8b8fd897d969dd6b1c0c3b1a186c055d5bbf7f2b8c6cfda1a674",
    ),
    ShardSpec(
        path="data/aym_norm/train-00000-of-00001.parquet",
        source="aym_norm",
        size_bytes=26693675,
        sha256="cde7a617713837f932bc53a959de8749f762c4412a32c7d094aa943a65abe305",
    ),
    ShardSpec(
        path="data/danistay/train-00000-of-00002.parquet",
        source="danistay",
        size_bytes=193086316,
        sha256="1e70274b30a340cd98dd5a85053d7edfdaf5df75cd13e4a45e3891e37e5852a9",
    ),
    ShardSpec(
        path="data/danistay/train-00001-of-00002.parquet",
        source="danistay",
        size_bytes=179788970,
        sha256="bfd4a4eaf7294cf787bf5aa27e8c01d3f50921b4136f924bdaa7c44b402c31fe",
    ),
    ShardSpec(
        path="data/emsal/train-00000-of-00009.parquet",
        source="emsal",
        size_bytes=203380874,
        sha256="b6d36eec396e27b82136cef9443e19156c0c64d1b1a9c6d7fc4e1b6ca82f39fa",
    ),
    ShardSpec(
        path="data/emsal/train-00001-of-00009.parquet",
        source="emsal",
        size_bytes=208049328,
        sha256="3b27692e13bf78f6badc7f694c5aee940f601ef56a2c8b85615ce5edc8f753f4",
    ),
    ShardSpec(
        path="data/emsal/train-00002-of-00009.parquet",
        source="emsal",
        size_bytes=198603569,
        sha256="fcfaf60d7295ec790448d363ca4a6e80abadf515f1b5778a613115f6d04428a9",
    ),
    ShardSpec(
        path="data/emsal/train-00003-of-00009.parquet",
        source="emsal",
        size_bytes=208474732,
        sha256="9df2d1557053d95178b8a1406da8e00940d5f03cf4bb8a0ad94189bb5add628e",
    ),
    ShardSpec(
        path="data/emsal/train-00004-of-00009.parquet",
        source="emsal",
        size_bytes=214842970,
        sha256="d6ea859c68ceb4cf23d5fdef08712afe4ebfe9596b3fbd069c7e5871728ea6bb",
    ),
    ShardSpec(
        path="data/emsal/train-00005-of-00009.parquet",
        source="emsal",
        size_bytes=213510220,
        sha256="de4775f0217bd7a81c94435d28fa89b3a2d8803ed06d2e314e88c701b49c752a",
    ),
    ShardSpec(
        path="data/emsal/train-00006-of-00009.parquet",
        source="emsal",
        size_bytes=208903469,
        sha256="ef16ff8886f88252f0c39b073b1afeb4d8ba968ead03d3c296dd8317c88184b5",
    ),
    ShardSpec(
        path="data/emsal/train-00007-of-00009.parquet",
        source="emsal",
        size_bytes=200325404,
        sha256="d355a02e54cd44e13f5d489971ac1c2213665526dfe07e9d930b91a20a356734",
    ),
    ShardSpec(
        path="data/emsal/train-00008-of-00009.parquet",
        source="emsal",
        size_bytes=94882609,
        sha256="7daaab6d27cb1162076e55b08cb7d0a7822fa33741c3eaf0c537d14453fc97fa",
    ),
    ShardSpec(
        path="data/yargitay/train-00000-of-00017.parquet",
        source="yargitay",
        size_bytes=203262814,
        sha256="bf99c9c1b9af7688bc1fc254c8130972a88f0fc66cc796a63f2d3c716f64680d",
    ),
    ShardSpec(
        path="data/yargitay/train-00001-of-00017.parquet",
        source="yargitay",
        size_bytes=212822247,
        sha256="ba2aefda121c0c47e069050efde7c4f7979fd95cdab4bf1f075f98882de9e018",
    ),
    ShardSpec(
        path="data/yargitay/train-00002-of-00017.parquet",
        source="yargitay",
        size_bytes=197307530,
        sha256="c13d9b719c03759a07a734f94d926196b52465d21da27107940f2e1c6aa11d78",
    ),
    ShardSpec(
        path="data/yargitay/train-00003-of-00017.parquet",
        source="yargitay",
        size_bytes=204007228,
        sha256="cf29d726b1626043814be0e552c6f91e0a755f0363d917e1d5b85ddc40fce291",
    ),
    ShardSpec(
        path="data/yargitay/train-00004-of-00017.parquet",
        source="yargitay",
        size_bytes=208620752,
        sha256="f00dfb6f832d99cf68e0566fe55c3eb8a3d5cebf5c092b15e559c5813b46be8c",
    ),
    ShardSpec(
        path="data/yargitay/train-00005-of-00017.parquet",
        source="yargitay",
        size_bytes=207822181,
        sha256="51cbe579050e9bd665925a41a1a1fd10a29bd1615cf951c2b8cc6f785c483ebc",
    ),
    ShardSpec(
        path="data/yargitay/train-00006-of-00017.parquet",
        source="yargitay",
        size_bytes=200246321,
        sha256="3e82bd819662163ba7ae488e25622e3363b68e397363bf064ea84e0263f7bc76",
    ),
    ShardSpec(
        path="data/yargitay/train-00007-of-00017.parquet",
        source="yargitay",
        size_bytes=209990435,
        sha256="75f28f4a67681969240218fd638f927b3b5c889dfd50710fcf1d95adeed046c7",
    ),
    ShardSpec(
        path="data/yargitay/train-00008-of-00017.parquet",
        source="yargitay",
        size_bytes=210041383,
        sha256="982e5aa49df1b6f99185c53b02f1b06ae0559d189d7fb00070c9857355bd0726",
    ),
    ShardSpec(
        path="data/yargitay/train-00009-of-00017.parquet",
        source="yargitay",
        size_bytes=194213547,
        sha256="53a9afe88fd89390c615d723dd78eca84fd10fc5781ef564ec8e3648b492b56d",
    ),
    ShardSpec(
        path="data/yargitay/train-00010-of-00017.parquet",
        source="yargitay",
        size_bytes=203451140,
        sha256="d497b1714b614dbbd21402bb39382dfdea68444f2f38bf040c3f72435bc34f77",
    ),
    ShardSpec(
        path="data/yargitay/train-00011-of-00017.parquet",
        source="yargitay",
        size_bytes=192455102,
        sha256="d2e18ae058a6dc94c606612c8d12bce6a27ed62f7e6719f92cb69b2d41f0a3da",
    ),
    ShardSpec(
        path="data/yargitay/train-00012-of-00017.parquet",
        source="yargitay",
        size_bytes=190238895,
        sha256="1144f300c68ea4c8fdb281da53bab340539bafbe098df77f7a47aaa1b23bc340",
    ),
    ShardSpec(
        path="data/yargitay/train-00013-of-00017.parquet",
        source="yargitay",
        size_bytes=195441702,
        sha256="010e63a4c91f9709a20d9330bbf2998ddbb39e643c82ca8f80e53c05b432c111",
    ),
    ShardSpec(
        path="data/yargitay/train-00014-of-00017.parquet",
        source="yargitay",
        size_bytes=195320269,
        sha256="1e89eb74effaad1f32547e1d3cead1672dc012bc1138737e025ff20c6a66bd95",
    ),
    ShardSpec(
        path="data/yargitay/train-00015-of-00017.parquet",
        source="yargitay",
        size_bytes=187952620,
        sha256="2ba1231dd25ea600cea4ec9d54dc3d718c51df28a21ecc3b5868dea63338a9eb",
    ),
    ShardSpec(
        path="data/yargitay/train-00016-of-00017.parquet",
        source="yargitay",
        size_bytes=57477144,
        sha256="205481193de56643c908421a5811c8ff3907894c2d83db5680cf22dc1447acd2",
    ),
)

SHARDS_BY_PATH = {shard.path: shard for shard in SHARDS}


def shard_url(shard: ShardSpec) -> str:
    """Return pinned Hugging Face download URL for a shard."""
    return f"{BASE_RESOLVE_URL}/{shard.path.lstrip('/')}"


def db_filename_for_source(source: str) -> str:
    """Map dataset source name to its target SQLite filename."""
    key = (source or "").strip().lower()
    if key not in _DB_FILENAME_BY_SOURCE:
        raise ValueError(f"Bilinmeyen kaynak: {source!r}")
    return _DB_FILENAME_BY_SOURCE[key]


def filter_shards(
    sources: Sequence[str] | None = None,
    shard_paths: Sequence[str] | None = None,
) -> list[ShardSpec]:
    """Filter pinned shards by source names and/or explicit shard paths."""
    wanted_sources = None
    if sources:
        normalized = {s.strip().lower() for s in sources if s.strip()}
        if "all" not in normalized:
            unknown = sorted(normalized - set(VALID_SOURCES))
            if unknown:
                raise ValueError(f"Geçersiz kaynak(lar): {', '.join(unknown)}")
            wanted_sources = normalized

    wanted_paths = None
    if shard_paths:
        wanted_paths = {p.strip().lstrip("/") for p in shard_paths if p.strip()}
        unknown_paths = sorted(wanted_paths - set(SHARDS_BY_PATH))
        if unknown_paths:
            raise ValueError(f"Manifestte bulunmayan shard(lar): {', '.join(unknown_paths)}")

    out: list[ShardSpec] = []
    for shard in SHARDS:
        if wanted_sources is not None and shard.source not in wanted_sources:
            continue
        if wanted_paths is not None and shard.path not in wanted_paths:
            continue
        out.append(shard)
    return out


def manifest_summary() -> dict[str, Any]:
    """Return byte and shard count summary by source."""
    by_source: dict[str, dict[str, int]] = {}
    total_bytes = 0
    for shard in SHARDS:
        entry = by_source.setdefault(shard.source, {"shards": 0, "size_bytes": 0})
        entry["shards"] += 1
        entry["size_bytes"] += shard.size_bytes
        total_bytes += shard.size_bytes
    return {
        "dataset_repo": DATASET_REPO,
        "dataset_revision": DATASET_REVISION,
        "total_shards": len(SHARDS),
        "total_bytes": total_bytes,
        "by_source": by_source,
    }
