"""Anayasa Mahkemesi Kararlar Bilgi Bankası (KBB) JSON API."""

from __future__ import annotations

import base64
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

from hukuk_mcp.http import HttpClient, RateLimitError
from hukuk_mcp.markdown_util import html_to_markdown, paginate

NORM_HOST = "https://normkararlarbilgibankasi.anayasa.gov.tr"
BIREYSEL_HOST = "https://kararlarbilgibankasi.anayasa.gov.tr"
SEARCH = "/api/core/public/search"
NORM = "NormDenetimi"
BIREYSEL = "BireyselBasvuru"


def _encode_token(uuid: str) -> str:
    raw = f"kbb:{uuid}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_token(token: str) -> str | None:
    try:
        padded = token + "=" * (-len(token) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except Exception:
        return None
    if decoded.startswith("kbb:"):
        return decoded[4:]
    return None


def build_url(karar_tipi: str, uuid: str) -> str:
    host = NORM_HOST if karar_tipi == NORM else BIREYSEL_HOST
    token = _encode_token(uuid)
    return f"{host}/kbb/pages/search/{karar_tipi}?id={quote(token)}&type={karar_tipi}"


def parse_url(document_url: str) -> tuple[str | None, str | None]:
    parsed = urlparse(document_url)
    qs = parse_qs(parsed.query)
    karar_tipi = qs.get("type", [None])[0]
    path = parsed.path or ""
    if karar_tipi not in (NORM, BIREYSEL):
        if "NormDenetimi" in path or "/ND/" in path:
            karar_tipi = NORM
        elif "BireyselBasvuru" in path or "/BB/" in path:
            karar_tipi = BIREYSEL
    uuid = None
    token = qs.get("id", [None])[0]
    if token:
        uuid = _decode_token(token) or token
    return karar_tipi, uuid


class AnayasaClient:
    def __init__(self) -> None:
        self.http = HttpClient(
            extra_headers={"Origin": BIREYSEL_HOST, "Referer": f"{BIREYSEL_HOST}/"},
            timeout=60.0,
        )

    async def aclose(self) -> None:
        await self.http.aclose()

    async def search(
        self,
        keywords: str,
        decision_type: str = "bireysel_basvuru",
        page: int = 1,
        size: int = 10,
    ) -> dict[str, Any]:
        karar_tipi = NORM if decision_type in ("norm_denetimi", "norm", NORM) else BIREYSEL
        host = NORM_HOST if karar_tipi == NORM else BIREYSEL_HOST
        body: dict[str, Any] = {
            "kararTipi": karar_tipi,
            "page": max(page, 1),
            "size": min(max(size, 1), 20),
        }
        if keywords:
            body["query"] = keywords
        try:
            payload = await self.http.post_json(f"{host}{SEARCH}", body)
        except RateLimitError as exc:
            return {"error": "rate_limit", "retry_after": exc.retry_after, "message": str(exc)}
        decisions = []
        for item in payload.get("data") or []:
            uuid = str(item.get("id") or "")
            esas = item.get("esasNo") or ""
            karar = item.get("kararNo") or ""
            basvuru = item.get("basvuruNo") or ""
            ref = ""
            if esas and karar:
                ref = f"E. {esas} K. {karar}"
            elif basvuru:
                ref = f"B. No: {basvuru}"
            decisions.append(
                {
                    "id": uuid,
                    "referans": ref,
                    "tarih": item.get("kararTarihi") or "",
                    "konu": item.get("kararKonusu") or item.get("basvuruKonusu") or "",
                    "sonuc": item.get("sonuc") or item.get("kararSonucu") or "",
                    "document_url": build_url(karar_tipi, uuid) if uuid else "",
                }
            )
        return {
            "decision_type": "norm_denetimi" if karar_tipi == NORM else "bireysel_basvuru",
            "total": payload.get("total") or 0,
            "page": page,
            "decisions": decisions,
        }

    async def get_document(self, document_url: str, page: int = 1) -> dict[str, Any]:
        karar_tipi, uuid = parse_url(document_url)
        if not uuid:
            return {"error": "document_url içinden karar kimliği okunamadı.", "source_url": document_url}
        if karar_tipi is None:
            karar_tipi = BIREYSEL
        host = NORM_HOST if karar_tipi == NORM else BIREYSEL_HOST
        try:
            payload = await self.http.post_json(
                f"{host}{SEARCH}",
                {"kararTipi": karar_tipi, "id": uuid, "page": 1, "size": 1},
            )
        except RateLimitError as exc:
            return {"error": "rate_limit", "retry_after": exc.retry_after, "message": str(exc)}
        records = payload.get("data") or []
        if not records:
            return {"error": "Karar bulunamadı.", "source_url": document_url}
        record = records[0]
        html = record.get("icerik") or ""
        markdown = html_to_markdown(html) if html else ""
        header_lines = [
            f"Tür: {'Norm denetimi' if karar_tipi == NORM else 'Bireysel başvuru'}",
            f"Esas: {record.get('esasNo') or '-'}",
            f"Karar: {record.get('kararNo') or '-'}",
            f"Başvuru: {record.get('basvuruNo') or '-'}",
            f"Tarih: {record.get('kararTarihi') or '-'}",
        ]
        full = "\n".join(header_lines) + "\n\n" + markdown
        return {"source_url": document_url, "id": uuid, **paginate(full, page)}

    async def health(self) -> dict[str, Any]:
        try:
            payload = await self.http.post_json(
                f"{BIREYSEL_HOST}{SEARCH}",
                {"kararTipi": BIREYSEL, "query": "mülkiyet", "page": 1, "size": 1},
            )
        except Exception as exc:
            return {"status": "unhealthy", "reason": str(exc)}
        total = payload.get("total") or 0
        return {"status": "healthy" if total else "degraded", "total_sample": total}
