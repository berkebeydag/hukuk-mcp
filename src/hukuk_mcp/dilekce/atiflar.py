"""Mevzuat / karar atıflarını dilekçe şablonuna yerleştirme."""

from __future__ import annotations

import json
import re
from typing import Any

_HUKUKI = re.compile(
    r"(HUKUKİ SEBEPLER\n-+\n)([\s\S]*?)(?=\nDELİLLER\n|\nSONUÇ VE TALEP\n|\nİÇTİHAT)",
    re.MULTILINE,
)


def parse_atif_list(raw: str | list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    text = str(raw).strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Serbest satırlar: her satır bir atıf başlığı
        return [{"baslik": ln.strip(), "excerpt": ""} for ln in text.splitlines() if ln.strip()]
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        return [data]
    return []


def format_mevzuat_atiflari(items: list[dict[str, Any]]) -> str:
    if not items:
        return ""
    lines: list[str] = []
    for i, it in enumerate(items, 1):
        madde = str(it.get("madde_no") or "").strip()
        baslik = str(it.get("baslik") or it.get("mevzuat_adi") or it.get("title") or "").strip()
        mid = str(it.get("mevzuat_id") or "").strip()
        excerpt = str(it.get("excerpt") or it.get("ozet") or it.get("text") or "").strip()
        excerpt = re.sub(r"\s+", " ", excerpt)[:700]
        head = f"{i}. "
        if madde:
            head += f"Madde {madde}"
            if baslik:
                head += f" — {baslik}"
        elif baslik:
            head += baslik
        else:
            head += "Mevzuat atfı"
        if mid:
            head += f" (mevzuat_id: {mid})"
        lines.append(head)
        if excerpt:
            lines.append(f"   {excerpt}")
    lines.append(
        "\n[Yukarıdaki atıflar MCP aramasından geldi; metni dilekçeye uygun şekilde özetle, "
        "uydurma madde ekleme.]"
    )
    return "\n".join(lines)


def format_karar_atiflari(items: list[dict[str, Any]]) -> str:
    if not items:
        return ""
    lines: list[str] = []
    for i, it in enumerate(items, 1):
        daire = str(it.get("daire") or it.get("mahkeme") or "").strip()
        esas = str(it.get("esas_no") or "").strip()
        karar = str(it.get("karar_no") or "").strip()
        tarih = str(it.get("karar_tarihi") or "").strip()
        doc = str(it.get("document_id") or "").strip()
        excerpt = str(it.get("excerpt") or it.get("ozet") or it.get("content") or "").strip()
        excerpt = re.sub(r"\s+", " ", excerpt)[:700]
        parts = [p for p in (daire, f"E. {esas}" if esas else "", f"K. {karar}" if karar else "", tarih) if p]
        head = f"{i}. " + " — ".join(parts) if parts else f"{i}. İçtihat"
        if doc:
            head += f" (document_id: {doc})"
        lines.append(head)
        if excerpt:
            lines.append(f"   {excerpt}")
    lines.append(
        "\n[Yalnızca bu künyeleri kullan; listede olmayan esas/karar no uydurma. "
        "Gerekirse get_karar ile tam metni doğrula.]"
    )
    return "\n".join(lines)


def inject_atiflar(markdown: str, *, mevzuat: list[dict[str, Any]], karar: list[dict[str, Any]]) -> str:
    """HUKUKİ SEBEPLER ve İÇTİHAT bölümlerine atıfları yerleştir."""
    md = markdown
    mev_text = format_mevzuat_atiflari(mevzuat)
    kar_text = format_karar_atiflari(karar)

    if mev_text:
        if _HUKUKI.search(md):
            md = _HUKUKI.sub(lambda m: m.group(1) + mev_text + "\n", md, count=1)
        else:
            md = md.replace(
                "\nDELİLLER\n",
                f"\nHUKUKİ SEBEPLER\n---------------\n{mev_text}\n\nDELİLLER\n",
                1,
            )

    if kar_text:
        block = (
            f"\nİÇTİHAT (MCP araması — uydurma yok)\n"
            f"----------------\n{kar_text}\n"
        )
        if "\nİÇTİHAT" in md:
            md = re.sub(
                r"\nİÇTİHAT[\s\S]*?(?=\nDELİLLER\n|\nSONUÇ VE TALEP\n|\nEKLER\n)",
                block + "\n",
                md,
                count=1,
            )
        elif "\nDELİLLER\n" in md:
            md = md.replace("\nDELİLLER\n", block + "\nDELİLLER\n", 1)
        else:
            md += "\n" + block

    return md


def normalize_mevzuat_hit(raw: dict[str, Any], *, mevzuat_adi: str = "") -> dict[str, Any]:
    return {
        "madde_no": str(raw.get("madde_no") or ""),
        "baslik": str(raw.get("baslik") or mevzuat_adi or raw.get("mevzuat_adi") or ""),
        "mevzuat_id": str(raw.get("mevzuat_id") or ""),
        "excerpt": str(raw.get("excerpt") or raw.get("text") or "")[:800],
    }


def normalize_karar_hit(raw: dict[str, Any], excerpt: str = "") -> dict[str, Any]:
    return {
        "mahkeme": str(raw.get("mahkeme") or ""),
        "daire": str(raw.get("daire") or ""),
        "esas_no": str(raw.get("esas_no") or ""),
        "karar_no": str(raw.get("karar_no") or ""),
        "karar_tarihi": str(raw.get("karar_tarihi") or ""),
        "document_id": str(raw.get("document_id") or ""),
        "excerpt": (excerpt or str(raw.get("excerpt") or raw.get("ozet") or ""))[:800],
    }
