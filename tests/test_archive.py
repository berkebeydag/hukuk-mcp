from __future__ import annotations

from pathlib import Path

import pytest

from hukuk_mcp.archive.ingest import ingest_row_batches
from hukuk_mcp.archive.manifest import (
    DATASET_REVISION,
    SHARDS,
    db_filename_for_source,
    filter_shards,
    manifest_summary,
    shard_url,
)
from hukuk_mcp.archive.schema import (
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


def test_tr_fold_and_fts_query():
    assert tr_fold("KIDEM TAZMİNATI İŞE İADE") == "kıdem tazminatı işe iade"
    assert tr_fold("I\u0307STANBUL ÇĞÖŞÜ Âîû") == "istanbul çğöşü aiu"
    assert tr_fold("Yargıtay’ın") == "yargıtay'ın"

    folded = fold_fts_query('"KIDEM TAZMİNATI" AND (FESİH OR İHBAR*) NOT court:CEZA')
    assert folded == '"kıdem tazminatı" AND ( fesih OR ihbar* ) NOT court:ceza'


def test_chunk_pack_roundtrip():
    texts = [
        "Birinci karar metni — kıdem tazminatı.",
        "",
        "Üçüncü karar metni — ÇĞÖŞÜİı.",
    ]
    blob, raw_len = pack_chunk(texts)
    assert raw_len == sum(len(t.encode("utf-8")) for t in texts)
    for idx, expected in enumerate(texts):
        assert unpack_chunk_item(blob, idx) == expected
    with pytest.raises(IndexError):
        unpack_chunk_item(blob, 3)


def test_manifest_pinned_30_shards():
    assert DATASET_REVISION == "e9062174adcdee8386b94cebd01df7264268e86b"
    assert len(SHARDS) == 30
    sources = {s.source for s in SHARDS}
    assert sources == {"aym_norm", "aym_bb", "danistay", "emsal", "yargitay"}
    for s in SHARDS:
        assert s.size_bytes > 0
        assert len(s.sha256) == 64
        assert shard_url(s).startswith(
            "https://huggingface.co/datasets/mrfg/turkish-court-decisions/resolve/"
            "e9062174adcdee8386b94cebd01df7264268e86b/"
        )
    summary = manifest_summary()
    assert summary["total_shards"] == 30
    assert summary["total_bytes"] == 5498650426
    assert len(filter_shards(sources=["aym_norm", "aym_bb"])) == 2
    assert db_filename_for_source("aym_norm") == "aym.sqlite"
    assert db_filename_for_source("aym_bb") == "aym.sqlite"
    assert db_filename_for_source("yargitay") == "yargitay.sqlite"


def test_official_urls_all_five_sources():
    y = official_urls("yargitay", "1200912600")
    assert y["primary"] == "https://mevzuat.adalet.gov.tr/ictihat/1200912600"
    assert y["portal_api"] == "https://karararama.yargitay.gov.tr/getDokuman?id=1200912600"

    d = official_urls("danistay", "17314400")
    assert d["primary"] == "https://mevzuat.adalet.gov.tr/ictihat/17314400"
    assert "getDokuman?id=17314400" in d["portal_api"]

    e = official_urls("emsal", "397257200")
    assert e["primary"] == "https://mevzuat.adalet.gov.tr/ictihat/397257200"
    assert e["portal_api"] == "https://emsal.uyap.gov.tr/getDokuman?id=397257200"

    an = official_urls("aym_norm", "e50a9288-6a5b-b920-e04e-43e88f8586ad")
    assert an["primary"].startswith("https://normkararlarbilgibankasi.anayasa.gov.tr/kbb/pages/search/NormDenetimi?id=")
    assert "&type=NormDenetimi" in an["primary"]

    ab = official_urls("aym_bb", "9041a7a1-6cdc-d5bd-4229-3202a1fed526")
    assert ab["primary"].startswith("https://kararlarbilgibankasi.anayasa.gov.tr/kbb/pages/search/BireyselBasvuru?id=")
    assert "&type=BireyselBasvuru" in ab["primary"]


def test_resumable_ingest_and_turkish_fts5(tmp_path: Path):
    db_path = tmp_path / "yargitay.sqlite"
    rows = [
        (
            f"yargitay:{100 + i}",
            "yargitay",
            str(100 + i),
            "9. Hukuk Dairesi" if i % 2 == 0 else "22. Hukuk Dairesi",
            f"2024/{i + 1}",
            f"2025/{i + 10}",
            "2025-02-01",
            2025,
            2,
            "KIDEM TAZMİNATI VE İŞE İADE TALEBİ HAKKINDA KARAR."
            if i == 0
            else f"Genel ticari alacak davası metni {i}.",
            50,
            0,
            f"sha256:hash{i}",
        )
        for i in range(5)
    ]

    # Run 1: partial ingest (max_rows=2)
    conn = open_db(db_path)
    init_db(conn)
    res1 = ingest_row_batches(
        conn,
        shard_path="data/yargitay/sample.parquet",
        source="yargitay",
        batches=[rows[:2], rows[2:]],
        chunk_size=2,
        max_rows=2,
    )
    assert res1["status"] == "in_progress"
    assert res1["rows_added"] == 2
    assert res1["last_row_idx"] == 1
    conn.close()

    # Run 2: resume remaining 3 rows
    conn = open_db(db_path)
    res2 = ingest_row_batches(
        conn,
        shard_path="data/yargitay/sample.parquet",
        source="yargitay",
        batches=[rows[:2], rows[2:]],
        chunk_size=2,
    )
    assert res2["status"] == "done"
    assert res2["rows_added"] == 3
    assert res2["rows_loaded"] == 5
    assert res2["total_rows"] == 5
    create_secondary_indexes(conn)
    conn.close()

    # Run 3: instant skip when done
    conn = open_db(db_path)
    res3 = ingest_row_batches(
        conn,
        shard_path="data/yargitay/sample.parquet",
        source="yargitay",
        batches=[rows],
    )
    assert res3["skipped"] is True
    assert res3["rows_added"] == 0
    conn.close()

    # Read-only verification: Turkish ALL-CAPS folding + roundtrip text + URLs
    ro = open_db(db_path, read_only=True)
    try:
        status = db_status(ro)
        assert status["decisions"] == 5
        assert status["shards"][0]["status"] == "done"

        q = fold_fts_query('"kıdem tazminatı" AND "işe iade"')
        hits = ro.execute(
            "SELECT d.uid FROM search JOIN decisions AS d ON d.rowid = search.rowid "
            "WHERE search MATCH ? ORDER BY rank",
            (q,),
        ).fetchall()
        assert [h[0] for h in hits] == ["yargitay:100"]

        doc = get_decision_by_uid(ro, "yargitay:100")
        assert doc is not None
        assert doc["text"] == "KIDEM TAZMİNATI VE İŞE İADE TALEBİ HAKKINDA KARAR."
        assert doc["urls"]["primary"] == "https://mevzuat.adalet.gov.tr/ictihat/100"
        assert get_decision_by_rowid(ro, doc["rowid"])["uid"] == "yargitay:100"
    finally:
        ro.close()
