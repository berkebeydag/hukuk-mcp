import os

import pytest

from hukuk_mcp.clients.bedesten import BedestenClient

pytestmark = pytest.mark.live


@pytest.mark.skipif(os.getenv("HUKUK_LIVE", "1") == "0", reason="live API disabled")
@pytest.mark.asyncio
async def test_search_tmk():
    client = BedestenClient()
    try:
        result = await client.search_mevzuat(mevzuat_no="4721", mevzuat_tur="KANUN")
        if result.get("error") == "rate_limit":
            pytest.skip("Bedesten rate limit")
        docs = result.get("documents") or []
        assert docs, result
        assert any("4721" in str(d.get("mevzuat_no")) for d in docs)
        mid = docs[0]["mevzuat_id"]
        content = await client.get_mevzuat_content(mid, page=1)
        if content.get("error") == "rate_limit":
            pytest.skip("Bedesten rate limit")
        assert content.get("total_chars", 0) > 100
        assert "content" in content
    finally:
        await client.aclose()


@pytest.mark.skipif(os.getenv("HUKUK_LIVE", "1") == "0", reason="live API disabled")
@pytest.mark.asyncio
async def test_search_karar_bosanma():
    client = BedestenClient()
    try:
        result = await client.search_karar(
            "boşanma",
            court_types=["YARGITAYKARARI"],
            page=1,
        )
        if result.get("error") == "rate_limit":
            pytest.skip("Bedesten rate limit")
        assert result.get("decisions"), result
        doc_id = result["decisions"][0]["document_id"]
        body = await client.get_karar(doc_id, page=1)
        if body.get("error") == "rate_limit":
            pytest.skip("Bedesten rate limit")
        assert body.get("total_chars", 0) > 50
    finally:
        await client.aclose()
