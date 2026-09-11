"""bedesten.adalet.gov.tr — mevzuat ve emsal karar (kamu, oturum yok)."""

from __future__ import annotations

import base64
import logging
from typing import Any

from hukuk_mcp.constants import (
    COURT_TYPES,
    MEVZUAT_TURLERI,
    resolve_birim,
    to_iso_end,
    to_iso_start,
)
from hukuk_mcp.http import HttpClient, RateLimitError
from hukuk_mcp.markdown_util import bytes_to_markdown, paginate, split_maddeler, match_boolean

logger = logging.getLogger(__name__)

BASE = "https://bedesten.adalet.gov.tr"
MEVZUAT = f"{BASE}/mevzuat"
KARAR = f"{BASE}/emsal-karar"
APP = "UyapMevzuat"

HEADERS = {
    "AdaletApplicationName": APP,
    "Origin": "https://mevzuat.adalet.gov.tr",
    "Referer": "https://mevzuat.adalet.gov.tr/",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-site",
}


def _meta_error(payload: dict[str, Any]) -> str | None:
    meta = payload.get("metadata") or {}
    if str(meta.get("FMTY", "")).upper() == "ERROR":
        return str(meta.get("FMTE") or meta.get("FMU") or "Bedesten hata döndü.")
    return None


class BedestenClient:
    def __init__(self) -> None:
        self.http = HttpClient(extra_headers=HEADERS, timeout=60.0)

    async def aclose(self) -> None:
        await self.http.aclose()

    async def search_mevzuat(
        self,
        *,
        phrase: str = "",
        mevzuat_adi: str = "",
        mevzuat_no: str = "",
        mevzuat_tur: str = "",
        tam_cumle: bool = False,
        resmi_gazete_tarihi_start: str = "",
        resmi_gazete_tarihi_end: str = "",
        resmi_gazete_sayisi: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        tur_list: list[str] | None = None
        if mevzuat_tur:
            tur_list = [t.strip().upper() for t in mevzuat_tur.split(",") if t.strip()]
            invalid = [t for t in tur_list if t not in MEVZUAT_TURLERI]
            if invalid:
                return {"error": f"Geçersiz tür: {invalid}. Geçerli: {', '.join(MEVZUAT_TURLERI)}"}
        if not any([phrase, mevzuat_adi, mevzuat_no]) and not tur_list:
            tur_list = list(MEVZUAT_TURLERI)

        data: dict[str, Any] = {
            "pageSize": min(max(page_size, 1), 20),
            "pageNumber": max(page, 1),
            "sortFields": ["RESMI_GAZETE_TARIHI"],
            "sortDirection": "desc",
        }
        if tur_list:
            data["mevzuatTurList"] = tur_list
        if mevzuat_no:
            data["mevzuatNo"] = mevzuat_no
        if resmi_gazete_sayisi:
            data["resmiGazeteSayisi"] = resmi_gazete_sayisi
        if resmi_gazete_tarihi_start:
            data["resmiGazeteTarihiStart"] = resmi_gazete_tarihi_start
        if resmi_gazete_tarihi_end:
            data["resmiGazeteTarihiEnd"] = resmi_gazete_tarihi_end
        if mevzuat_adi:
            term = f'"{mevzuat_adi}"' if tam_cumle else mevzuat_adi
            data["mevzuatAdi"] = term
        if phrase:
            data["phrase"] = phrase

        try:
            payload = await self.http.post_json(
                f"{MEVZUAT}/searchDocuments",
                {"data": data, "applicationName": APP, "paging": True},
            )
        except RateLimitError as exc:
            return {"error": "rate_limit", "retry_after": exc.retry_after, "message": str(exc)}

        err = _meta_error(payload)
        if err:
            return {"error": err, "documents": [], "total": 0}

        inner = payload.get("data") or {}
        docs = inner.get("mevzuatList") or []
        compact = []
        for doc in docs:
            tur = doc.get("mevzuatTur") or {}
            tur_name = tur.get("description") or tur.get("name") if isinstance(tur, dict) else tur
            compact.append(
                {
                    "mevzuat_id": str(doc.get("mevzuatId") or ""),
                    "mevzuat_no": doc.get("mevzuatNo"),
                    "mevzuat_adi": doc.get("mevzuatAdi"),
                    "tur": tur_name,
                    "rg_tarihi": doc.get("resmiGazeteTarihi"),
                    "rg_sayisi": doc.get("resmiGazeteSayisi"),
                    "gerekce_id": doc.get("gerekceId"),
                    "url": doc.get("url"),
                }
            )
        return {
            "documents": compact,
            "total": inner.get("total") or len(compact),
            "page": page,
        }

    async def get_mevzuat_content(self, mevzuat_id: str, page: int = 1) -> dict[str, Any]:
        markdown, err = await self._mevzuat_document(mevzuat_id, "MEVZUAT")
        if err:
            return {"error": err, "mevzuat_id": mevzuat_id}
        paged = paginate(markdown, page)
        return {"mevzuat_id": mevzuat_id, **paged}

    async def get_madde_tree(self, mevzuat_id: str) -> dict[str, Any]:
        try:
            payload = await self.http.post_json(
                f"{MEVZUAT}/mevzuatMaddeTree",
                {"data": {"mevzuatId": mevzuat_id}, "applicationName": APP},
            )
        except RateLimitError as exc:
            return {"error": "rate_limit", "retry_after": exc.retry_after, "message": str(exc)}
        err = _meta_error(payload)
        tree_text = _format_tree(payload.get("data")) if not err else ""
        if tree_text:
            return {"mevzuat_id": mevzuat_id, "tree": tree_text}
        markdown, err2 = await self._mevzuat_document(mevzuat_id, "MEVZUAT")
        if err2:
            return {"error": err or err2, "mevzuat_id": mevzuat_id}
        lines = [
            f"- {a['baslik']}"
            for a in split_maddeler(markdown)
            if a.get("madde_no")
        ]
        return {
            "mevzuat_id": mevzuat_id,
            "tree": "\n".join(lines),
            "note": "Madde ağacı tam metinden üretildi.",
        }

    async def get_gerekce(self, gerekce_id: str, page: int = 1) -> dict[str, Any]:
        try:
            payload = await self.http.post_json(
                f"{MEVZUAT}/getGerekceContent",
                {
                    "data": {
                        "gerekceId": gerekce_id,
                        "mimetype": "text/html",
                        "applicationName": APP,
                    }
                },
            )
        except RateLimitError as exc:
            return {"error": "rate_limit", "retry_after": exc.retry_after, "message": str(exc)}
        err = _meta_error(payload)
        if err:
            markdown, err2 = await self._mevzuat_document(gerekce_id, "GEREKCE")
            if err2:
                return {"error": err, "gerekce_id": gerekce_id}
            return {"gerekce_id": gerekce_id, **paginate(markdown, page)}
        markdown = _content_to_markdown(payload.get("data") or {})
        return {"gerekce_id": gerekce_id, **paginate(markdown, page)}

    async def search_within(
        self,
        mevzuat_id: str,
        keyword: str,
        *,
        case_sensitive: bool = False,
        max_results: int = 25,
    ) -> dict[str, Any]:
        markdown, err = await self._mevzuat_document(mevzuat_id, "MEVZUAT")
        if err:
            return {"error": err, "mevzuat_id": mevzuat_id}
        hits = []
        for article in split_maddeler(markdown):
            if match_boolean(article["text"], keyword, case_sensitive):
                excerpt = article["text"][:800]
                hits.append(
                    {
                        "madde_no": article["madde_no"],
                        "baslik": article["baslik"],
                        "excerpt": excerpt,
                    }
                )
            if len(hits) >= max_results:
                break
        return {
            "mevzuat_id": mevzuat_id,
            "keyword": keyword,
            "match_count": len(hits),
            "matches": hits,
        }

    async def search_karar(
        self,
        phrase: str,
        court_types: list[str] | None = None,
        birim_adi: str = "ALL",
        karar_tarihi_start: str = "",
        karar_tarihi_end: str = "",
        page: int = 1,
    ) -> dict[str, Any]:
        types = court_types or ["YARGITAYKARARI", "DANISTAYKARAR"]
        bad = [t for t in types if t not in COURT_TYPES]
        if bad:
            return {"error": f"Geçersiz mahkeme türü: {bad}. Geçerli: {', '.join(COURT_TYPES)}"}
        data: dict[str, Any] = {
            "pageSize": 10,
            "pageNumber": max(page, 1),
            "itemTypeList": types,
            "phrase": phrase,
            "sortFields": ["KARAR_TARIHI"],
            "sortDirection": "desc",
        }
        birim = resolve_birim(birim_adi)
        if birim:
            data["birimAdi"] = birim
        start = to_iso_start(karar_tarihi_start)
        end = to_iso_end(karar_tarihi_end)
        if start:
            data["kararTarihiStart"] = start
        if end:
            data["kararTarihiEnd"] = end
        try:
            payload = await self.http.post_json(
                f"{KARAR}/searchDocuments",
                {"data": data, "applicationName": APP, "paging": True},
            )
        except RateLimitError as exc:
            return {"error": "rate_limit", "retry_after": exc.retry_after, "message": str(exc)}
        err = _meta_error(payload)
        if err:
            return {"error": err, "decisions": [], "total": 0}
        inner = payload.get("data") or {}
        decisions = []
        for item in inner.get("emsalKararList") or []:
            item_type = item.get("itemType") or {}
            decisions.append(
                {
                    "document_id": str(item.get("documentId") or ""),
                    "mahkeme": item_type.get("description") or item_type.get("name"),
                    "daire": item.get("birimAdi"),
                    "esas_no": item.get("esasNo"),
                    "karar_no": item.get("kararNo"),
                    "karar_tarihi": item.get("kararTarihiStr") or item.get("kararTarihi"),
                }
            )
        return {
            "decisions": decisions,
            "total": inner.get("total") or 0,
            "page": page,
            "searched_courts": types,
        }

    async def get_karar(self, document_id: str, page: int = 1) -> dict[str, Any]:
        try:
            payload = await self.http.post_json(
                f"{KARAR}/getDocumentContent",
                {"data": {"documentId": document_id}, "applicationName": APP},
            )
        except RateLimitError as exc:
            return {"error": "rate_limit", "retry_after": exc.retry_after, "message": str(exc)}
        err = _meta_error(payload)
        if err:
            return {"error": err, "document_id": document_id}
        markdown = _content_to_markdown(payload.get("data") or {})
        return {
            "document_id": document_id,
            "source_url": f"https://mevzuat.adalet.gov.tr/ictihat/{document_id}",
            **paginate(markdown, page),
        }

    async def health(self) -> dict[str, Any]:
        try:
            payload = await self.http.post_json(
                f"{KARAR}/searchDocuments",
                {
                    "data": {
                        "pageSize": 5,
                        "pageNumber": 1,
                        "itemTypeList": ["YARGITAYKARARI"],
                        "phrase": "karar",
                        "sortFields": ["KARAR_TARIHI"],
                        "sortDirection": "desc",
                    },
                    "applicationName": APP,
                    "paging": True,
                },
            )
        except RateLimitError as exc:
            return {"status": "rate_limited", "retry_after": exc.retry_after}
        except Exception as exc:
            return {"status": "unhealthy", "reason": str(exc)}
        inner = (payload.get("data") or {}) if isinstance(payload, dict) else {}
        total = inner.get("total") or 0
        if _meta_error(payload):
            return {"status": "unhealthy", "reason": _meta_error(payload)}
        return {"status": "healthy" if total else "degraded", "total_sample": total}

    async def _mevzuat_document(self, doc_id: str, document_type: str) -> tuple[str, str | None]:
        try:
            payload = await self.http.post_json(
                f"{MEVZUAT}/getDocumentContent",
                {
                    "data": {"id": doc_id, "documentType": document_type},
                    "applicationName": APP,
                },
            )
        except RateLimitError as exc:
            return "", f"rate_limit ({exc.retry_after:.0f}s)"
        err = _meta_error(payload)
        if err:
            return "", err
        return _content_to_markdown(payload.get("data") or {}), None


def _content_to_markdown(data: dict[str, Any]) -> str:
    content = data.get("content") or data.get("html") or ""
    mime = data.get("mimeType") or data.get("mimetype") or "text/html"
    if not content:
        return ""
    if isinstance(content, str) and not content.lstrip().startswith("<"):
        try:
            raw = base64.b64decode(content)
        except Exception:
            return bytes_to_markdown(content.encode("utf-8", errors="replace"), mime)
        return bytes_to_markdown(raw, mime)
    if isinstance(content, str):
        return bytes_to_markdown(content.encode("utf-8", errors="replace"), mime)
    return ""


def _format_tree(node: Any, indent: int = 0) -> str:
    if node is None:
        return ""
    if isinstance(node, list):
        return "\n".join(_format_tree(n, indent) for n in node if n)
    if not isinstance(node, dict):
        return f"{'  ' * indent}- {node}"
    label = (
        node.get("maddeBaslik")
        or node.get("title")
        or node.get("description")
        or node.get("maddeNo")
        or node.get("name")
        or ""
    )
    mid = node.get("maddeId") or node.get("id") or ""
    gid = node.get("gerekceId") or ""
    extra = ""
    if mid:
        extra += f" maddeId:{mid}"
    if gid:
        extra += f" gerekceId:{gid}"
    line = f"{'  ' * indent}- {label}{extra}".rstrip()
    children = node.get("children") or node.get("childList") or node.get("maddeList") or []
    rest = [_format_tree(c, indent + 1) for c in children]
    parts = [line] + [p for p in rest if p]
    return "\n".join(p for p in parts if p)
