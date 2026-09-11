"""UYAP Emsal kamu karar araması (kişisel dava dosyası değil)."""

from __future__ import annotations

from typing import Any

from hukuk_mcp.http import HttpClient, RateLimitError
from hukuk_mcp.markdown_util import html_to_markdown, paginate

BASE = "https://emsal.uyap.gov.tr"


class EmsalClient:
    def __init__(self) -> None:
        self.http = HttpClient(
            extra_headers={
                "Origin": BASE,
                "Referer": f"{BASE}/",
                "X-Requested-With": "XMLHttpRequest",
            },
            timeout=45.0,
            verify=False,
        )

    async def aclose(self) -> None:
        await self.http.aclose()

    async def search(
        self,
        keyword: str,
        *,
        page: int = 1,
        page_size: int = 10,
        start_date: str = "",
        end_date: str = "",
        esas_yil: str = "",
        karar_yil: str = "",
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "arananKelime": keyword,
            "siralama": "1",
            "siralamaDirection": "desc",
            "pageSize": min(max(page_size, 1), 10),
            "pageNumber": max(page, 1),
        }
        if start_date:
            data["baslangicTarihi"] = start_date
        if end_date:
            data["bitisTarihi"] = end_date
        if esas_yil:
            data["esasYil"] = esas_yil
        if karar_yil:
            data["kararYil"] = karar_yil
        try:
            payload = await self.http.post_json(f"{BASE}/aramadetaylist", {"data": data})
        except RateLimitError as exc:
            return {"error": "rate_limit", "retry_after": exc.retry_after, "message": str(exc)}
        inner = (payload.get("data") or {}) if isinstance(payload, dict) else {}
        rows = inner.get("data") or []
        decisions = []
        for row in rows:
            kid = str(row.get("id") or "")
            decisions.append(
                {
                    "id": kid,
                    "daire": row.get("daire"),
                    "esas_no": row.get("esasNo"),
                    "karar_no": row.get("kararNo"),
                    "karar_tarihi": row.get("kararTarihi"),
                    "durum": row.get("durum"),
                    "document_url": f"{BASE}/getDokuman?id={kid}" if kid else "",
                }
            )
        return {
            "decisions": decisions,
            "total": inner.get("recordsTotal") or 0,
            "page": page,
        }

    async def get_document(self, decision_id: str, page: int = 1) -> dict[str, Any]:
        url = f"{BASE}/getDokuman?id={decision_id}"
        try:
            payload = await self.http.get_json(url)
        except RateLimitError as exc:
            return {"error": "rate_limit", "retry_after": exc.retry_after, "message": str(exc)}
        html = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(html, str) or not html.strip():
            return {"error": "Belge içeriği boş.", "id": decision_id, "source_url": url}
        markdown = html_to_markdown(html)
        return {"id": decision_id, "source_url": url, **paginate(markdown, page)}

    async def health(self) -> dict[str, Any]:
        try:
            payload = await self.http.post_json(
                f"{BASE}/aramadetaylist",
                {
                    "data": {
                        "arananKelime": "karar",
                        "siralama": "1",
                        "siralamaDirection": "desc",
                        "pageSize": 5,
                        "pageNumber": 1,
                    }
                },
            )
        except Exception as exc:
            return {"status": "unhealthy", "reason": str(exc)}
        inner = payload.get("data") or {}
        total = inner.get("recordsTotal") or 0
        return {"status": "healthy" if total else "degraded", "total_sample": total}
