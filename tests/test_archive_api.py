"""Unit tests for the read-only archive HTTP API and MCP hybrid integration."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from hukuk_mcp.archive.api import ArchiveHTTPServer, ArchiveStore
from hukuk_mcp.archive.schema import init_db, open_db, pack_chunk
from hukuk_mcp.archive.text_util import tr_fold
from hukuk_mcp.clients.archive import ArchiveClient, make_archive_id, parse_archive_id


def _build_sample_db(db_dir: Path) -> None:
    conn = open_db(db_dir / "yargitay.sqlite")
    init_db(conn)
    texts = [
        "Yargıtay 9. Hukuk Dairesi: İşçinin kıdem tazminatı ve yıllık izin alacağı İstanbul mahkemesince kabul edilmiştir.",
        "Yargıtay 2. Hukuk Dairesi: Evlilik birliğinin sarsılması nedeniyle boşanma ve nafaka talebi Iğdır aile mahkemesinde görülmüştür.",
    ]
    blob, raw_bytes = pack_chunk(texts)
    conn.execute(
        "INSERT INTO text_chunks (chunk_id, doc_count, raw_bytes, blob) VALUES (?, ?, ?, ?)",
        (1, len(texts), raw_bytes, blob),
    )
    rows = [
        (
            1,
            "yargitay:1001",
            "yargitay",
            "1001",
            "9. Hukuk Dairesi",
            tr_fold("9. Hukuk Dairesi"),
            "2024/1184",
            "2024/7078",
            "2024-05-10",
            2024,
            5,
            len(texts[0]),
            0,
            "abc",
            1,
            0,
        ),
        (
            2,
            "yargitay:1002",
            "yargitay",
            "1002",
            "2. Hukuk Dairesi",
            tr_fold("2. Hukuk Dairesi"),
            "2023/555",
            "2023/999",
            "2023-11-20",
            2023,
            11,
            len(texts[1]),
            0,
            "def",
            1,
            1,
        ),
    ]
    conn.executemany(
        "INSERT INTO decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows
    )
    conn.executemany(
        "INSERT INTO search (rowid, court, body) VALUES (?, ?, ?)",
        [
            (1, tr_fold("9. Hukuk Dairesi"), tr_fold(texts[0])),
            (2, tr_fold("2. Hukuk Dairesi"), tr_fold(texts[1])),
        ],
    )
    conn.commit()
    conn.close()


@pytest.fixture()
def archive_server(tmp_path: Path):
    _build_sample_db(tmp_path)
    store = ArchiveStore(tmp_path, cache_kib=2048)
    api_key = "test-secret-token-123"
    httpd = ArchiveHTTPServer(("127.0.0.1", 0), store, api_key)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}", api_key
    httpd.shutdown()
    httpd.server_close()


def test_health_and_auth(archive_server):
    base_url, api_key = archive_server
    # /health needs no auth
    with urlopen(f"{base_url}/health") as resp:
        assert resp.status == 200
        data = json.loads(resp.read().decode("utf-8"))
        assert data["status"] == "ok"
        assert data["total_decisions"] == 2

    # /v1/search without auth -> 401
    with pytest.raises(HTTPError) as exc:
        urlopen(f"{base_url}/v1/search?q=kidem")
    assert exc.value.code == 401

    # /v1/search with wrong auth -> 401
    req = Request(f"{base_url}/v1/search?q=kidem", headers={"Authorization": "Bearer wrong"})
    with pytest.raises(HTTPError) as exc2:
        urlopen(req)
    assert exc2.value.code == 401

    # /v1/search with valid auth -> 200
    req_ok = Request(
        f"{base_url}/v1/search?q=k%C4%B1dem",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    with urlopen(req_ok) as resp:
        assert resp.status == 200
        payload = json.loads(resp.read().decode("utf-8"))
        assert payload["count"] == 1
        assert payload["decisions"][0]["document_id"] == "1001"


@pytest.mark.asyncio
async def test_archive_client_turkish_case_folding_and_decision(archive_server):
    base_url, api_key = archive_server
    client = ArchiveClient(base_url=base_url, api_key=api_key)
    assert client.is_configured()

    # Turkish İ/ı/I/i case-folding check
    res1 = await client.search(q="İŞÇİNİN İSTANBUL")
    assert res1["total"] == 1
    assert res1["decisions"][0]["raw_document_id"] == "1001"
    assert res1["decisions"][0]["document_id"] == make_archive_id("yargitay", "1001")

    res2 = await client.search(q="IĞDIR BOŞANMA")
    assert res2["total"] == 1
    assert res2["decisions"][0]["raw_document_id"] == "1002"

    # Fetch full text
    doc = await client.get_decision("yargitay", "1001", page=1, page_size=5000)
    assert doc["esas_no"] == "2024/1184"
    assert "kıdem tazminatı" in doc["content"]
    assert doc["official_url"].startswith("https://mevzuat.adalet.gov.tr/ictihat/1001")


def test_parse_archive_id():
    assert parse_archive_id("arsiv:yargitay:12345") == ("yargitay", "12345")
    assert parse_archive_id("arsiv:aym_bb:2020/123") == ("aym_bb", "2020/123")
    assert parse_archive_id("yargitay:12345") is None
    assert parse_archive_id("") is None


@pytest.mark.asyncio
async def test_hybrid_search_and_fallback(archive_server, monkeypatch):
    from hukuk_mcp import server

    base_url, api_key = archive_server
    monkeypatch.setattr(server, "archive", ArchiveClient(base_url=base_url, api_key=api_key))

    # Hybrid search hits archive first
    raw = await server.search_karar(
        phrase="kıdem tazminatı",
        court_types=["YARGITAYKARARI"],
        birim_adi="ALL",
        karar_tarihi_start="",
        karar_tarihi_end="",
        esas_no="",
        karar_no="",
        esas_yil="",
        karar_yil="",
        mevzuat_no="",
        mevzuat_adi="",
        madde="",
        page=1,
        kaynak="hibrit",
        semantik=False,
    )
    data = json.loads(raw)
    assert data["kaynak"] == "arsiv"
    assert data["total"] == 1
    doc_id = data["decisions"][0]["document_id"]
    assert doc_id == "arsiv:yargitay:1001"

    # get_karar resolves arsiv: IDs
    raw_doc = await server.get_karar(document_id=doc_id, page=1)
    doc_data = json.loads(raw_doc)
    assert doc_data["kaynak"] == "arsiv"
    assert "kıdem tazminatı" in doc_data["content"]

    # When archive returns empty, hybrid falls back to bedesten
    async def fake_bedesten_search(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "decisions": [
                {"document_id": "bed-999", "birim_adi": "Test Daire", "esas_no": "2025/1"}
            ]
        }

    monkeypatch.setattr(server.bedesten, "search_karar", fake_bedesten_search)
    raw_fb = await server.search_karar(
        phrase="arsivdeolmayanterimxyz",
        court_types=["YARGITAYKARARI"],
        birim_adi="ALL",
        karar_tarihi_start="",
        karar_tarihi_end="",
        esas_no="",
        karar_no="",
        esas_yil="",
        karar_yil="",
        mevzuat_no="",
        mevzuat_adi="",
        madde="",
        page=1,
        kaynak="hibrit",
        semantik=False,
    )
    fb_data = json.loads(raw_fb)
    assert fb_data["total"] == 1
    assert fb_data["decisions"][0]["document_id"] == "bed-999"
    assert "canlı API denendi" in fb_data.get("note", "")


def test_mcp_streamable_http_endpoint(archive_server):
    base_url, api_key = archive_server
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    # initialize
    req_init = Request(
        f"{base_url}/mcp",
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).encode(),
        headers=headers,
        method="POST",
    )
    with urlopen(req_init) as resp:
        assert resp.status == 200
        body = json.loads(resp.read().decode("utf-8"))
        assert body["result"]["serverInfo"]["name"] == "Hukuk MCP"

    # tools/list
    req_list = Request(
        f"{base_url}/mcp",
        data=json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).encode(),
        headers=headers,
        method="POST",
    )
    with urlopen(req_list) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        names = {t["name"] for t in body["result"]["tools"]}
        assert {"search_karar", "get_karar", "archive_status"}.issubset(names)

    # tools/call search_karar
    req_call = Request(
        f"{base_url}/mcp",
        data=json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "search_karar", "arguments": {"q": "İŞÇİNİN KIDEM"}},
            }
        ).encode(),
        headers=headers,
        method="POST",
    )
    with urlopen(req_call) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        payload = json.loads(body["result"]["content"][0]["text"])
        assert payload["count"] == 1
        assert payload["decisions"][0]["document_id"] == "1001"
