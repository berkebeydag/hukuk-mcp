"""Yargıtay ve Danıştay resmi karararama API'leri (Bedesten dışı ikinci kaynak)."""

from __future__ import annotations

from typing import Any

from hukuk_mcp.http import HttpClient, RateLimitError
from hukuk_mcp.markdown_util import html_to_markdown, paginate

YARGITAY = "https://karararama.yargitay.gov.tr"
DANISTAY = "https://karararama.danistay.gov.tr"


def _rate(exc: RateLimitError) -> dict[str, Any]:
    return {"error": "rate_limit", "retry_after": exc.retry_after, "message": str(exc)}


def _compact(row: dict[str, Any], mahkeme: str, prefix: str, host: str) -> dict[str, Any]:
    kid = str(row.get("id") or "")
    return {
        "document_id": f"{prefix}:{kid}" if kid else "",
        "kaynak": "resmi",
        "mahkeme": mahkeme,
        "daire": row.get("daire"),
        "esas_no": row.get("esasNo"),
        "karar_no": row.get("kararNo"),
        "karar_tarihi": row.get("kararTarihi"),
        "document_url": f"{host}/getDokuman?id={kid}" if kid else "",
    }


class KarararamaClient:
    def __init__(self) -> None:
        extra = {
            "X-Requested-With": "XMLHttpRequest",
            "Origin": YARGITAY,
            "Referer": f"{YARGITAY}/",
        }
        self.yargitay = HttpClient(extra_headers=extra, timeout=45.0, verify=False)
        self.danistay = HttpClient(
            extra_headers={
                "X-Requested-With": "XMLHttpRequest",
                "Origin": DANISTAY,
                "Referer": f"{DANISTAY}/",
            },
            timeout=45.0,
            verify=False,
        )

    async def aclose(self) -> None:
        await self.yargitay.aclose()
        await self.danistay.aclose()

    async def search_yargitay(
        self,
        phrase: str,
        *,
        birim_adi: str = "ALL",
        page: int = 1,
        esas_no: str = "",
        karar_no: str = "",
        esas_yil: str = "",
        karar_yil: str = "",
        start_date: str = "",
        end_date: str = "",
    ) -> dict[str, Any]:
        from hukuk_mcp.constants import split_esas_karar

        data: dict[str, Any] = {
            "arananKelime": phrase,
            "birimYrgKurulDaire": birim_adi or "ALL",
            "pageSize": 10,
            "pageNumber": max(page, 1),
        }
        ey, es = split_esas_karar(esas_no)
        ky, ks = split_esas_karar(karar_no)
        if esas_yil or ey:
            data["esasYil"] = esas_yil or ey
        if ey or es:
            if es:
                data["esasIlkSiraNo"] = es
                data["esasSonSiraNo"] = es
        if karar_yil or ky:
            data["kararYil"] = karar_yil or ky
        if ks:
            data["kararIlkSiraNo"] = ks
            data["kararSonSiraNo"] = ks
        if start_date:
            data["baslangicTarihi"] = _to_tr_date(start_date)
        if end_date:
            data["bitisTarihi"] = _to_tr_date(end_date)
        try:
            payload = await self.yargitay.post_json(f"{YARGITAY}/aramadetaylist", {"data": data})
        except RateLimitError as exc:
            return _rate(exc)
        return _parse_list(payload, "Yargıtay", "yargitay", YARGITAY, page)

    async def search_danistay(
        self,
        phrase: str,
        *,
        page: int = 1,
        daire: str = "",
        esas_no: str = "",
        karar_no: str = "",
        esas_yil: str = "",
        karar_yil: str = "",
        mevzuat_no: str = "",
        mevzuat_adi: str = "",
        madde: str = "",
        start_date: str = "",
        end_date: str = "",
    ) -> dict[str, Any]:
        from hukuk_mcp.constants import split_esas_karar

        ey, es = split_esas_karar(esas_no)
        ky, ks = split_esas_karar(karar_no)
        detailed = any(
            [
                daire and daire.upper() != "ALL",
                esas_yil,
                karar_yil,
                ey,
                es,
                ky,
                ks,
                mevzuat_no,
                mevzuat_adi,
                madde,
            ]
        )
        if detailed:
            data: dict[str, Any] = {
                "siralama": "1",
                "siralamaDirection": "desc",
                "pageSize": 10,
                "pageNumber": max(page, 1),
            }
            if daire and daire.upper() != "ALL":
                data["daire"] = daire
            if esas_yil or ey:
                data["esasYil"] = esas_yil or ey
            if es:
                data["esasIlkSiraNo"] = es
                data["esasSonSiraNo"] = es
            if karar_yil or ky:
                data["kararYil"] = karar_yil or ky
            if ks:
                data["kararIlkSiraNo"] = ks
                data["kararSonSiraNo"] = ks
            if start_date:
                data["baslangicTarihi"] = _to_tr_date(start_date)
            if end_date:
                data["bitisTarihi"] = _to_tr_date(end_date)
            if mevzuat_no:
                data["mevzuatNumarasi"] = mevzuat_no
            if mevzuat_adi:
                data["mevzuatAdi"] = mevzuat_adi
            if madde:
                data["madde"] = madde
            endpoint = f"{DANISTAY}/aramadetaylist"
        else:
            words = [w for w in (phrase or "").split() if w] or ["karar"]
            data = {
                "andKelimeler": ['"' + w.strip('"') + '"' for w in words[:8]],
                "pageSize": 10,
                "pageNumber": max(page, 1),
            }
            if start_date:
                data["baslangicTarihi"] = _to_tr_date(start_date)
            if end_date:
                data["bitisTarihi"] = _to_tr_date(end_date)
            endpoint = f"{DANISTAY}/aramalist"
        try:
            payload = await self.danistay.post_json(endpoint, {"data": data})
        except RateLimitError as exc:
            return _rate(exc)
        return _parse_list(payload, "Danıştay", "danistay", DANISTAY, page)

    async def get_document(self, document_id: str, page: int = 1) -> dict[str, Any]:
        prefix, raw_id = split_resmi_id(document_id)
        if not raw_id:
            return {"error": "Geçersiz resmi karar kimliği.", "document_id": document_id}
        if prefix == "yargitay":
            url = f"{YARGITAY}/getDokuman?id={raw_id}"
            http = self.yargitay
        elif prefix == "danistay":
            url = f"{DANISTAY}/getDokuman?id={raw_id}&arananKelime="
            http = self.danistay
        else:
            return {"error": "Kaynak yargitay veya danistay olmalı.", "document_id": document_id}
        try:
            payload = await http.get_json(url)
        except RateLimitError as exc:
            return _rate(exc)
        html = _extract_html(payload)
        if not html:
            return {"error": "Belge içeriği boş.", "document_id": document_id, "source_url": url}
        return {
            "document_id": document_id,
            "kaynak": "resmi",
            "source_url": url,
            **paginate(html_to_markdown(html), page),
        }

    async def health(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        try:
            y = await self.search_yargitay("karar", page=1)
            out["yargitay"] = {
                "status": "healthy" if y.get("total") else "degraded",
                "total_sample": y.get("total") or 0,
            }
        except Exception as exc:
            out["yargitay"] = {"status": "unhealthy", "reason": str(exc)}
        try:
            d = await self.search_danistay("karar", page=1)
            out["danistay"] = {
                "status": "healthy" if d.get("total") else "degraded",
                "total_sample": d.get("total") or 0,
            }
        except Exception as exc:
            out["danistay"] = {"status": "unhealthy", "reason": str(exc)}
        return out


def split_resmi_id(document_id: str) -> tuple[str, str]:
    raw = (document_id or "").strip()
    if raw.startswith("resmi:"):
        raw = raw[6:]
    if ":" in raw:
        prefix, rest = raw.split(":", 1)
        return prefix.lower().strip(), rest.strip()
    return "", raw


def _parse_list(payload: dict[str, Any], mahkeme: str, prefix: str, host: str, page: int) -> dict[str, Any]:
    inner = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(inner, dict):
        inner = {}
    rows = inner.get("data") or []
    decisions = [_compact(row, mahkeme, prefix, host) for row in rows if isinstance(row, dict)]
    return {
        "decisions": decisions,
        "total": inner.get("recordsTotal") or inner.get("recordsFiltered") or len(decisions),
        "page": page,
        "kaynak": "resmi",
        "mahkeme": mahkeme,
    }


def _extract_html(payload: dict[str, Any]) -> str:
    if not isinstance(payload, dict):
        return ""
    data = payload.get("data")
    if isinstance(data, str) and data.strip():
        return data
    if isinstance(data, dict):
        for key in ("html", "content", "dokuman", "data"):
            val = data.get(key)
            if isinstance(val, str) and data_looks_like_html(val):
                return val
    return ""


def data_looks_like_html(value: str) -> bool:
    low = value.lstrip().lower()
    return "<" in low[:200]


def _to_tr_date(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if "." in value:
        return value.split("T")[0]
    if "-" in value:
        parts = value.split("T")[0].split("-")
        if len(parts) == 3:
            return f"{parts[2]}.{parts[1]}.{parts[0]}"
    return value
