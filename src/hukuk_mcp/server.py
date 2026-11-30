"""Hukuk MCP sunucusu — Cursor stdio."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastmcp import FastMCP
from pydantic import Field

from hukuk_mcp import __version__
from hukuk_mcp.clients.anayasa import AnayasaClient
from hukuk_mcp.clients.archive import (
    COURT_TYPE_TO_ARCHIVE_SOURCE,
    ArchiveClient,
    parse_archive_id,
)
from hukuk_mcp.clients.bedesten import BedestenClient
from hukuk_mcp.clients.emsal import EmsalClient
from hukuk_mcp.clients.karararama import KarararamaClient, split_resmi_id
from hukuk_mcp.clients.kurumlar import KURUMLAR, KurumClient
from hukuk_mcp.cache import DOC_TTL, SEARCH_TTL, doc_key, get as cache_get, put as cache_put, search_key
from hukuk_mcp.constants import COURT_TYPES, MEVZUAT_TURLERI, resolve_birim
from hukuk_mcp.dilekce.atiflar import normalize_karar_hit, normalize_mevzuat_hit, parse_atif_list
from hukuk_mcp.dilekce.sablonlar import dilekce_taslagi as build_dilekce
from hukuk_mcp.dilekce.uslup import combined_notes, list_samples, save_sample
from hukuk_mcp.semantic import apply as semantic_apply
from hukuk_mcp.semantic import detect_embedding, detect_llm_rerank, llm_rerank_models
from hukuk_mcp.udf.reader import read_udf_text
from hukuk_mcp.udf.writer import docx_to_udf, markdown_to_udf, resolve_output

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

mcp = FastMCP(
    name="Hukuk MCP",
    instructions=(
        "Türk hukuku araştırma ve dilekçe yardımcısı. "
        "Önce search_* ile kimlik al, sonra get_* ile tam metin çek. "
        "Arama listesi API sırasıyla (çoğunlukla tarih) gelir. "
        "Sen kullanıcının sorusuna anlamca en yakın sonuçları seç ve öne al; "
        "kelime birebir aynı olmasa da hukuki eş anlamlıları (ör. boşanma ≈ evlilik birliğinin sarsılması) bağla. "
        "Listede olmayan esas/karar no uydurma. "
        "Büyük metinler sayfalıdır — has_more ise page artır. "
        "search_karar kaynak=hepsi ile Bedesten + resmi karararama. "
        "Kurum kararları: search_kurum / get_kurum. "
        "KİK için karar numarasını 2025/UH.II-1801 biçiminde yaz; "
        "tam metin search_kurum document_id ile get_kurum. "
        "Dilekçe istendiğinde mutlaka önce dilekce_taslagi çağır ve dönen iskeletin dışına çıkma. "
        "Mahkeme satırı ...`NE ile biter. Satırlar: DAVACI, ADRES, VEKİLİ, ADRES, DAVALI, ADRES, "
        "KONU, DAVA DEĞERİ, AÇIKLAMALAR, DELİLLER, SONUÇ VE İSTEM. "
        "Kapanış: vekaleten saygılarımızla arz ve talep ederiz, ardından sağda Davacı Vekili ve Av. ad. "
        "Başka dilekçe düzeni kullanma. Yer tutucuları doldur, açıklamaları numaralı ve ayrıntılı yaz, "
        "uydurma madde/karar yazma. HUKUKİ SEBEPLER / İÇTİHAT doluysa yalnızca bunları kullan. "
        "Bitince aynı metni udf_yaz ile kaydet. "
        "Üretilen dilekçe hukuki tavsiye değildir; vekil göndermeden inceler."
    ),
)

bedesten = BedestenClient()
anayasa = AnayasaClient()
emsal = EmsalClient()
karararama = KarararamaClient()
kurumlar = KurumClient()
archive = ArchiveClient()


def _parse_year(value: str) -> int | None:
    s = (value or "").strip()
    if len(s) >= 4 and s[:4].isdigit():
        return int(s[:4])
    if len(s) >= 4 and s[-4:].isdigit():
        return int(s[-4:])
    return None


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


async def _rank(query: str, items: list[dict[str, Any]], enabled: bool) -> list[dict[str, Any]]:
    return await semantic_apply(query, items, enabled=enabled)


@mcp.tool(
    description="Mevzuat ara (kanun no, ad veya metin). Sonra mevzuat_id ile get_mevzuat_content kullan.",
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def search_mevzuat(
    phrase: str = Field("", description="Metin içi arama. Boş bırakılabilir."),
    mevzuat_adi: str = Field("", description="Başlık araması, örn. 'medenî kanun'."),
    mevzuat_no: str = Field("", description="Kanun numarası, örn. 4721, 5237."),
    mevzuat_tur: str = Field(
        "",
        description=f"Tür filtresi: {', '.join(MEVZUAT_TURLERI)}. Virgülle birden fazla.",
    ),
    tam_cumle: bool = Field(False, description="mevzuat_adi tam cümle eşleşsin."),
    resmi_gazete_tarihi_start: str = Field("", description="RG başlangıç GG/AA/YYYY"),
    resmi_gazete_tarihi_end: str = Field("", description="RG bitiş GG/AA/YYYY"),
    resmi_gazete_sayisi: str = Field("", description="RG sayısı"),
    page: int = Field(1, ge=1, description="Sayfa"),
    semantik: bool = Field(True, description="Sonuçları sorguya göre yeniden sırala."),
) -> str:
    result = await bedesten.search_mevzuat(
        phrase=phrase,
        mevzuat_adi=mevzuat_adi,
        mevzuat_no=mevzuat_no,
        mevzuat_tur=mevzuat_tur,
        tam_cumle=tam_cumle,
        resmi_gazete_tarihi_start=resmi_gazete_tarihi_start,
        resmi_gazete_tarihi_end=resmi_gazete_tarihi_end,
        resmi_gazete_sayisi=resmi_gazete_sayisi,
        page=page,
    )
    query = phrase or mevzuat_adi or mevzuat_no
    docs = result.get("documents")
    if isinstance(docs, list) and query:
        result["documents"] = await _rank(query, docs, semantik)
    return _dump(result)


@mcp.tool(
    description="search_mevzuat'tan gelen mevzuat_id ile tam metin (sayfalı Markdown). Kanun numarası değil.",
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def get_mevzuat_content(
    mevzuat_id: str = Field(..., description="search_mevzuat sonucu mevzuat_id"),
    page: int = Field(1, ge=1, description="5000 karakterlik sayfa"),
) -> str:
    return _dump(await bedesten.get_mevzuat_content(mevzuat_id, page))


@mcp.tool(
    description="Bir mevzuat içinde madde bazında AND/OR/NOT araması. Büyük kanunlar için tam metin yerine bunu kullan.",
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def search_within_mevzuat(
    mevzuat_id: str = Field(..., description="search_mevzuat sonucu mevzuat_id"),
    keyword: str = Field(..., description='Örn. boşanma AND evlilik  veya  "boşanma davası"'),
    case_sensitive: bool = Field(False, description="Büyük/küçük harf duyarlı"),
    max_results: int = Field(25, ge=1, le=50, description="En fazla madde"),
) -> str:
    return _dump(
        await bedesten.search_within(
            mevzuat_id, keyword, case_sensitive=case_sensitive, max_results=max_results
        )
    )


@mcp.tool(
    description="Mevzuat içindekiler / madde ağacı.",
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def get_mevzuat_madde_tree(
    mevzuat_id: str = Field(..., description="search_mevzuat sonucu mevzuat_id"),
) -> str:
    return _dump(await bedesten.get_madde_tree(mevzuat_id))


@mcp.tool(
    description="Kanun gerekçesi. search_mevzuat sonucundaki gerekce_id gerekir.",
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def get_mevzuat_gerekce(
    gerekce_id: str = Field(..., description="search_mevzuat sonucu gerekce_id"),
    page: int = Field(1, ge=1),
) -> str:
    return _dump(await bedesten.get_gerekce(gerekce_id, page))


@mcp.tool(
    description=(
        "Yargıtay, Danıştay, yerel hukuk, istinaf (BAM), KYB kararı ara. "
        "kaynak: bedesten | resmi | hepsi. Tam cümle için tırnak. Sonra get_karar."
    ),
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def search_karar(
    phrase: str = Field(..., description="Türkçe arama. Tam cümle için tırnak kullan."),
    court_types: list[str] = Field(
        default_factory=lambda: ["YARGITAYKARARI", "DANISTAYKARAR"],
        description=f"Mahkeme türleri: {', '.join(COURT_TYPES)}",
    ),
    birim_adi: str = Field(
        "ALL",
        description="Daire: ALL, H1-H23, C1-C23, HGK, D1-D17, IDDK vb.",
    ),
    karar_tarihi_start: str = Field("", description="YYYY-MM-DD"),
    karar_tarihi_end: str = Field("", description="YYYY-MM-DD"),
    esas_no: str = Field("", description="Esas no, örn. 2024/1184"),
    karar_no: str = Field("", description="Karar no, örn. 2024/7078"),
    esas_yil: str = Field("", description="Esas yılı YYYY"),
    karar_yil: str = Field("", description="Karar yılı YYYY"),
    mevzuat_no: str = Field("", description="Danıştay detay: kanun numarası"),
    mevzuat_adi: str = Field("", description="Danıştay detay: mevzuat adı"),
    madde: str = Field("", description="Danıştay detay: madde no"),
    page: int = Field(1, ge=1),
    kaynak: str = Field(
        "hibrit",
        description="hibrit (arşiv + canlı fallback), arsiv (sadece hızlı FTS5 arşivi), bedesten, resmi, hepsi.",
    ),
    semantik: bool = Field(True, description="Sonuçları sorguya göre yeniden sırala."),
) -> str:
    src = (kaynak or "hibrit").strip().lower()
    if src not in {"hibrit", "arsiv", "bedesten", "resmi", "hepsi"}:
        return _dump({"error": "kaynak hibrit, arsiv, bedesten, resmi veya hepsi olmalı."})
    types = court_types or ["YARGITAYKARARI", "DANISTAYKARAR"]
    if src == "hibrit" and not archive.is_configured():
        src = "bedesten"
    skey = search_key(
        phrase=phrase,
        court_types=types,
        birim_adi=birim_adi,
        karar_tarihi_start=karar_tarihi_start,
        karar_tarihi_end=karar_tarihi_end,
        esas_no=esas_no,
        karar_no=karar_no,
        esas_yil=esas_yil,
        karar_yil=karar_yil,
        mevzuat_no=mevzuat_no,
        mevzuat_adi=mevzuat_adi,
        madde=madde,
        page=page,
        kaynak=src,
    )
    cached = cache_get(skey)
    if cached:
        return _dump(cached)
    buckets: list[dict[str, Any]] = []
    errors: list[Any] = []
    notes: list[str] = []

    if src in {"hibrit", "arsiv"}:
        arch_sources = sorted(
            {COURT_TYPE_TO_ARCHIVE_SOURCE[t] for t in types if t in COURT_TYPE_TO_ARCHIVE_SOURCE}
        ) or ["yargitay", "danistay"]
        arch_court = "" if (birim_adi or "ALL").upper() == "ALL" else (resolve_birim(birim_adi) or birim_adi)
        y_from = _parse_year(karar_tarihi_start) or _parse_year(karar_yil)
        y_to = _parse_year(karar_tarihi_end) or _parse_year(karar_yil)
        arch = await archive.search(
            q=phrase,
            sources=arch_sources,
            court=arch_court,
            year_from=y_from,
            year_to=y_to,
            esas_no=esas_no,
            karar_no=karar_no,
            page=page,
        )
        if arch.get("error"):
            errors.append({"arsiv": arch.get("error")})
        else:
            buckets.extend(arch.get("decisions") or [])
        if src == "arsiv" or (src == "hibrit" and buckets):
            ranked = await _rank(phrase, _dedupe_karar(buckets), semantik)
            result: dict[str, Any] = {
                "decisions": ranked,
                "total": len(ranked),
                "page": page,
                "kaynak": "arsiv",
                "searched_courts": types,
            }
            if arch.get("elapsed_ms") is not None:
                result["elapsed_ms"] = arch["elapsed_ms"]
            if errors:
                result["partial_errors"] = errors
            if ranked:
                cache_put(skey, result, ttl=SEARCH_TTL)
            return _dump(result)
        notes.append("Arşivde sonuç bulunamadı/ulaşılamadı; canlı API denendi.")
        src = "bedesten"
    used_resmi = src in {"resmi", "hepsi"}
    if esas_no or karar_no or esas_yil or karar_yil or mevzuat_no or mevzuat_adi or madde:
        if src == "bedesten":
            used_resmi = True
            notes.append("Esas/karar/mevzuat filtresi resmi karararama ile de arandı.")
    if src in {"bedesten", "hepsi"}:
        bed = await bedesten.search_karar(
            phrase,
            court_types=types,
            birim_adi=birim_adi,
            karar_tarihi_start=karar_tarihi_start,
            karar_tarihi_end=karar_tarihi_end,
            page=page,
        )
        if bed.get("error") == "rate_limit" and src == "bedesten":
            used_resmi = True
            notes.append("Bedesten 429; resmi karararama denendi.")
            errors.append({"bedesten": bed.get("error")})
        elif bed.get("error"):
            errors.append({"bedesten": bed.get("error")})
            if src == "bedesten":
                used_resmi = True
                notes.append("Bedesten hata; resmi karararama denendi.")
        for item in bed.get("decisions") or []:
            item = dict(item)
            item.setdefault("kaynak", "bedesten")
            buckets.append(item)
    if used_resmi:
        want_y = not types or "YARGITAYKARARI" in types
        want_d = not types or "DANISTAYKARAR" in types
        resmi_birim = resolve_birim(birim_adi) or "ALL"
        if want_y:
            y = await karararama.search_yargitay(
                phrase,
                birim_adi=resmi_birim,
                page=page,
                esas_no=esas_no,
                karar_no=karar_no,
                esas_yil=esas_yil,
                karar_yil=karar_yil,
                start_date=karar_tarihi_start,
                end_date=karar_tarihi_end,
            )
            if y.get("error"):
                errors.append({"yargitay_resmi": y.get("error")})
            buckets.extend(y.get("decisions") or [])
        if want_d:
            d = await karararama.search_danistay(
                phrase,
                page=page,
                daire="" if resmi_birim == "ALL" else resmi_birim,
                esas_no=esas_no,
                karar_no=karar_no,
                esas_yil=esas_yil,
                karar_yil=karar_yil,
                mevzuat_no=mevzuat_no,
                mevzuat_adi=mevzuat_adi,
                madde=madde,
                start_date=karar_tarihi_start,
                end_date=karar_tarihi_end,
            )
            if d.get("error"):
                errors.append({"danistay_resmi": d.get("error")})
            buckets.extend(d.get("decisions") or [])
    merged = _dedupe_karar(buckets)
    ranked = await _rank(phrase, merged, semantik)
    result: dict[str, Any] = {
        "decisions": ranked,
        "total": len(ranked),
        "page": page,
        "kaynak": "hepsi" if used_resmi and src == "bedesten" and ranked else src,
        "searched_courts": types,
    }
    if notes:
        result["note"] = " ".join(notes)
    if errors:
        result["partial_errors"] = errors
    if ranked:
        cache_put(skey, result, ttl=SEARCH_TTL)
    return _dump(result)


@mcp.tool(
    description="Karar tam metni. search_karar document_id (bedesten veya yargitay:/danistay: önekli resmi id).",
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def get_karar(
    document_id: str = Field(..., description="search_karar document_id"),
    page: int = Field(1, ge=1),
) -> str:
    prefix, _ = split_resmi_id(document_id)
    ckey = doc_key("karar", f"{document_id}:{page}")
    cached = cache_get(ckey)
    if cached:
        return _dump(cached)
    arch_ref = parse_archive_id(document_id)
    if arch_ref:
        result = await archive.get_decision(arch_ref[0], arch_ref[1], page=page)
    elif prefix in {"yargitay", "danistay"}:
        result = await karararama.get_document(document_id, page)
    else:
        result = await bedesten.get_karar(document_id, page)
    if not result.get("error"):
        cache_put(ckey, result, ttl=DOC_TTL)
    return _dump(result)


@mcp.tool(
    description="AYM ara. decision_type: bireysel_basvuru veya norm_denetimi. Sonuçtaki document_url ile get_aym.",
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def search_aym(
    keywords: str = Field(..., description="Anahtar kelime, örn. ifade özgürlüğü"),
    decision_type: str = Field(
        "bireysel_basvuru",
        description="bireysel_basvuru veya norm_denetimi",
    ),
    page: int = Field(1, ge=1),
    semantik: bool = Field(True, description="Sonuçları sorguya göre yeniden sırala."),
) -> str:
    if archive.is_configured():
        aym_src = "aym_norm" if decision_type == "norm_denetimi" else "aym_bb"
        arch = await archive.search(q=keywords, sources=[aym_src], page=page)
        if not arch.get("error") and arch.get("decisions"):
            arch["decisions"] = await _rank(keywords, arch["decisions"], semantik)
            return _dump(arch)
    result = await anayasa.search(keywords, decision_type=decision_type, page=page)
    docs = result.get("decisions")
    if isinstance(docs, list):
        result["decisions"] = await _rank(keywords, docs, semantik)
    return _dump(result)


@mcp.tool(
    description="AYM karar tam metni. search_aym'den gelen document_url.",
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def get_aym(
    document_url: str = Field(..., description="search_aym document_url"),
    page: int = Field(1, ge=1),
) -> str:
    arch_ref = parse_archive_id(document_url)
    if arch_ref:
        return _dump(await archive.get_decision(arch_ref[0], arch_ref[1], page=page))
    return _dump(await anayasa.get_document(document_url, page))


@mcp.tool(
    description="UYAP Emsal kamu emsal kararı ara (kişisel UYAP dosyası değil).",
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def search_emsal(
    keyword: str = Field(..., description="Anahtar kelime"),
    page: int = Field(1, ge=1),
    start_date: str = Field("", description="GG.AA.YYYY"),
    end_date: str = Field("", description="GG.AA.YYYY"),
    esas_yil: str = Field("", description="Esas yılı"),
    karar_yil: str = Field("", description="Karar yılı"),
    semantik: bool = Field(True, description="Sonuçları sorguya göre yeniden sırala."),
) -> str:
    if archive.is_configured():
        y_from = _parse_year(start_date) or _parse_year(karar_yil)
        y_to = _parse_year(end_date) or _parse_year(karar_yil)
        arch = await archive.search(
            q=keyword,
            sources=["emsal"],
            year_from=y_from,
            year_to=y_to,
            page=page,
        )
        if not arch.get("error") and arch.get("decisions"):
            arch["decisions"] = await _rank(keyword, arch["decisions"], semantik)
            return _dump(arch)
    result = await emsal.search(
        keyword,
        page=page,
        start_date=start_date,
        end_date=end_date,
        esas_yil=esas_yil,
        karar_yil=karar_yil,
    )
    docs = result.get("decisions")
    if isinstance(docs, list):
        result["decisions"] = await _rank(keyword, docs, semantik)
    return _dump(result)


@mcp.tool(
    description="Emsal karar tam metni. search_emsal id alanı.",
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def get_emsal(
    decision_id: str = Field(..., description="search_emsal id"),
    page: int = Field(1, ge=1),
) -> str:
    arch_ref = parse_archive_id(decision_id)
    if arch_ref:
        return _dump(await archive.get_decision(arch_ref[0], arch_ref[1], page=page))
    return _dump(await emsal.get_document(decision_id, page))


@mcp.tool(
    description=(
        "Kurum kararı ara. kurum: kik, rekabet, sayistay, kvkk, bddk, btk, gib, "
        "sigorta_tahkim, uyusmazlik. KİK: karar_no=2025/UH.II-1801 veya phrase'e "
        "aynı numarayı / Karar Metni ifadesini yaz. Sonra get_kurum."
    ),
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def search_kurum(
    kurum: str = Field(..., description=f"Kurum kodu: {', '.join(KURUMLAR)}"),
    phrase: str = Field(..., description="Arama metni"),
    page: int = Field(1, ge=1),
    karar_turu: str = Field(
        "",
        description="KİK: uyusmazlik/duzenleyici/mahkeme. Sayıştay: genel_kurul/temyiz/daire.",
    ),
    extra: str = Field("", description="GİB için ek kanun no."),
    karar_no: str = Field("", description="KİK karar no, örn. 2025/UH.II-1801"),
    semantik: bool = Field(True, description="Sonuçları sorguya göre yeniden sırala."),
) -> str:
    result = await kurumlar.search(
        kurum, phrase, page=page, karar_turu=karar_turu, extra=extra, karar_no=karar_no
    )
    docs = result.get("documents")
    if isinstance(docs, list):
        result["documents"] = await _rank(phrase, docs, semantik)
    return _dump(result)


@mcp.tool(
    description="Kurum kararı tam metni. search_kurum document_id (kurum:id veya URL).",
    annotations={"readOnlyHint": True, "openWorldHint": True},
)
async def get_kurum(
    kurum: str = Field(..., description=f"Kurum kodu: {', '.join(KURUMLAR)}"),
    document_id: str = Field(..., description="search_kurum document_id"),
    page: int = Field(1, ge=1),
) -> str:
    return _dump(await kurumlar.get(kurum, document_id, page))


@mcp.tool(
    description="Bedesten, AYM, Emsal, resmi karararama ve kurum JSON API sağlık kontrolü.",
    annotations={"readOnlyHint": True, "idempotentHint": True},
)
async def check_kaynaklar() -> str:
    embed = await detect_embedding()
    llm = detect_llm_rerank()
    results = {
        "version": __version__,
        "bedesten": await bedesten.health(),
        "anayasa": await anayasa.health(),
        "emsal": await emsal.health(),
        "karararama": await karararama.health(),
        "kurumlar": await kurumlar.health(),
        "llm_rerank": (
            {
                "status": "ready",
                "base": llm[0],
                "models": llm_rerank_models(),
                "note": "Önce Muse Spark 1.3; dolu/hata olursa DeepSeek V4.1 Flash",
            }
            if llm
            else {
                "status": "off",
                "note": "OPENCODE_API_KEY (.env veya MCP env) ile açılır",
            }
        ),
        "embedding": (
            {"status": "ready", "base": embed[0], "model": embed[1], "kind": embed[2]}
            if embed
            else {
                "status": "optional",
                "note": "Vektör yoksa LLM rerank veya lexical kullanılır",
            }
        ),
    }
    return _dump(results)


@mcp.tool(
    description="Markdown metni yerel .udf dosyasına yazar (UYAP Editor'de açılır, imzasız). Kalın/italik/tablo korunur.",
)
async def udf_yaz(
    markdown: str = Field(..., description="Dilekçe metni (Markdown)."),
    filename: str = Field("dilekce.udf", description="Dosya adı veya tam yol"),
    output_dir: str = Field("", description="Klasör. Boşsa ./cikti"),
) -> str:
    path = resolve_output(filename, output_dir)
    written = markdown_to_udf(markdown, path)
    return _dump(
        {
            "path": str(written.resolve()),
            "uyari": "İmzasız UDF. UYAP Editor'de açıp kontrol edin; hukuki tavsiye değildir.",
        }
    )


@mcp.tool(
    description="Yerel .udf dosyasını Markdown olarak okur (eski dilekçeyi modele göstermek için).",
    annotations={"readOnlyHint": True},
)
async def udf_oku(
    path: str = Field(..., description="UDF dosya yolu"),
) -> str:
    try:
        text = read_udf_text(path)
    except Exception as exc:
        return _dump({"error": str(exc)})
    return _dump({"path": path, "markdown": text})


@mcp.tool(
    name="docx_to_udf",
    description="Word (.docx) dosyasını yerel .udf dosyasına çevirir; kalın, italik, tablo ve girinti korunur.",
)
async def convert_docx_to_udf(
    docx_path: str = Field(..., description="Kaynak .docx yolu"),
    filename: str = Field("", description="Hedef .udf adı. Boşsa aynı isim."),
    output_dir: str = Field("", description="Klasör. Boşsa ./cikti"),
) -> str:
    from pathlib import Path

    src = Path(docx_path)
    if not src.exists():
        return _dump({"error": f"docx bulunamadı: {docx_path}"})
    name = filename or (src.stem + ".udf")
    path = resolve_output(name, output_dir)
    try:
        written = docx_to_udf(src, path)
    except Exception as exc:
        return _dump({"error": str(exc)})
    return _dump({"path": str(written.resolve())})


@mcp.tool(
    description="Yerel UDF/DOCX/MD dilekçeyi üslup örneği olarak kaydeder (./uslup).",
)
async def uslup_kaydet(
    path: str = Field(..., description="Örnek dilekçe yolu (.udf, .docx, .md, .txt)"),
    etiket: str = Field("", description="Kısa etiket, örn. 'aile cevap'"),
    klasor: str = Field("", description="Üslup klasörü. Boşsa ./uslup"),
) -> str:
    return _dump(save_sample(path, label=etiket, folder=klasor))


@mcp.tool(
    description="Kayıtlı üslup örneklerini listeler.",
    annotations={"readOnlyHint": True},
)
async def uslup_liste(
    klasor: str = Field("", description="Üslup klasörü. Boşsa ./uslup"),
) -> str:
    return _dump(list_samples(klasor))


@mcp.tool(
    description=(
        "Zorunlu dilekçe iskeleti (mahkeme`NE, DAVACI/ADRES/VEKİLİ/DAVALI/KONU/DAVA DEĞERİ, SONUÇ VE İSTEM). "
        "arastir=true ise konu/sorguyla mevzuat+karar arar ve HUKUKİ SEBEPLER / İÇTİHAT'a yerleştirir. "
        "Elle atıf için atif_mevzuat_json / atif_karar_json verilebilir. "
        "İskeleti doldur; bitince udf_yaz."
    ),
)
async def dilekce_taslagi(
    tur: str = Field(..., description="dava | cevap | islah | istinaf | temyiz | icra_itiraz"),
    mahkeme: str = Field("", description="Mahkeme adı"),
    davaci: str = Field("", description="Davacı / talep eden"),
    davali: str = Field("", description="Davalı / karşı taraf"),
    konu: str = Field("", description="Kısa konu / hukuki nitelendirme"),
    dosya_no: str = Field("", description="Esas no"),
    vekil: str = Field("", description="Vekil ad soyad, baro, sicil"),
    ekler: str = Field("", description="Ek listesi; satır veya ; ile ayır"),
    icra_dairesi: str = Field("", description="İcra itirazında daire adı"),
    takip_no: str = Field("", description="İcra takip / dosya no"),
    karar_ozeti: str = Field("", description="İstinaf/temyizde karar künyesi"),
    arastir: bool = Field(
        False,
        description="True ise mevzuat+karar ara ve şablona otomatik yerleştir.",
    ),
    arastirma_sorgusu: str = Field(
        "",
        description="Arama metni. Boşsa konu kullanılır.",
    ),
    max_mevzuat: int = Field(3, ge=0, le=8, description="Kaç madde atfı"),
    max_karar: int = Field(3, ge=0, le=8, description="Kaç karar atfı"),
    karar_ozet_cek: bool = Field(
        True,
        description="İlk kararlar için kısa metin özeti çek (daha yavaş).",
    ),
    atif_mevzuat_json: str = Field(
        "",
        description='Elle mevzuat atıfları JSON listesi: [{"madde_no","baslik","excerpt","mevzuat_id"}]',
    ),
    atif_karar_json: str = Field(
        "",
        description='Elle karar atıfları JSON: [{"daire","esas_no","karar_no","excerpt","document_id"}]',
    ),
    uslup: bool = Field(True, description="Kayıtlı yerel örneklerin üslubunu ekle."),
    uslup_klasor: str = Field("", description="Üslup klasörü. Boşsa ./uslup"),
) -> str:
    notes = combined_notes(uslup_klasor) if uslup else ""
    mev_list = parse_atif_list(atif_mevzuat_json)
    kar_list = parse_atif_list(atif_karar_json)
    arastirma_meta: dict[str, Any] = {"arastirildi": False}

    query = (arastirma_sorgusu or konu or "").strip()
    if arastir and query:
        found_m, found_k, arastirma_meta = await _arastir_atiflar(
            query,
            max_mevzuat=max_mevzuat,
            max_karar=max_karar,
            karar_ozet_cek=karar_ozet_cek,
        )
        if not mev_list:
            mev_list = found_m
        if not kar_list:
            kar_list = found_k

    result = build_dilekce(
        tur,
        mahkeme=mahkeme,
        davaci=davaci,
        davali=davali,
        konu=konu,
        dosya_no=dosya_no,
        vekil=vekil,
        ekler=ekler,
        icra_dairesi=icra_dairesi,
        takip_no=takip_no,
        karar_ozeti=karar_ozeti,
        uslup_notlari=notes,
        atif_mevzuat=mev_list,
        atif_karar=kar_list,
    )
    if "error" not in result:
        result["arastirma"] = arastirma_meta
        result["atif_mevzuat"] = mev_list
        result["atif_karar"] = kar_list
    return _dump(result)


async def _arastir_atiflar(
    query: str,
    *,
    max_mevzuat: int,
    max_karar: int,
    karar_ozet_cek: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    meta: dict[str, Any] = {"arastirildi": True, "sorgu": query, "uyarilar": []}
    mev_out: list[dict[str, Any]] = []
    kar_out: list[dict[str, Any]] = []

    if max_mevzuat > 0:
        try:
            mres = await bedesten.search_mevzuat(phrase=query, mevzuat_adi=query)
            docs = mres.get("documents") or []
            if isinstance(docs, list) and docs:
                docs = await _rank(query, docs, True)
            for doc in (docs or [])[:3]:
                if len(mev_out) >= max_mevzuat:
                    break
                mid = str(doc.get("mevzuat_id") or "")
                adi = str(doc.get("mevzuat_adi") or doc.get("title") or "")
                if mid:
                    within = await bedesten.search_within(mid, query, max_results=max_mevzuat)
                    matches = within.get("matches") or []
                    if matches:
                        for hit in matches:
                            if len(mev_out) >= max_mevzuat:
                                break
                            row = normalize_mevzuat_hit(hit, mevzuat_adi=adi)
                            row["mevzuat_id"] = mid
                            mev_out.append(row)
                    elif adi:
                        mev_out.append(
                            normalize_mevzuat_hit(
                                {"baslik": adi, "mevzuat_id": mid, "excerpt": ""},
                                mevzuat_adi=adi,
                            )
                        )
                elif adi:
                    mev_out.append(normalize_mevzuat_hit({"baslik": adi}, mevzuat_adi=adi))
            if mres.get("error"):
                meta["uyarilar"].append(f"mevzuat: {mres.get('error')}")
        except Exception as exc:
            meta["uyarilar"].append(f"mevzuat: {exc}")

    if max_karar > 0:
        try:
            kres = await bedesten.search_karar(
                query,
                court_types=["YARGITAYKARARI", "DANISTAYKARAR"],
            )
            decisions = kres.get("decisions") or []
            if isinstance(decisions, list) and decisions:
                decisions = await _rank(query, decisions, True)
            for dec in (decisions or [])[:max_karar]:
                excerpt = ""
                doc_id = str(dec.get("document_id") or "")
                if karar_ozet_cek and doc_id and len(kar_out) < 2:
                    try:
                        full = await bedesten.get_karar(doc_id, page=1)
                        excerpt = str(full.get("content") or "")[:700]
                        if full.get("error"):
                            meta["uyarilar"].append(f"karar {doc_id}: {full.get('error')}")
                    except Exception as exc:
                        meta["uyarilar"].append(f"karar ozet: {exc}")
                kar_out.append(normalize_karar_hit(dec, excerpt=excerpt))
            if kres.get("error"):
                meta["uyarilar"].append(f"karar: {kres.get('error')}")
        except Exception as exc:
            meta["uyarilar"].append(f"karar: {exc}")

    meta["mevzuat_bulunan"] = len(mev_out)
    meta["karar_bulunan"] = len(kar_out)
    return mev_out, kar_out, meta


def _dedupe_karar(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    out: list[dict[str, Any]] = []
    for item in items:
        key = (
            str(item.get("esas_no") or "").strip(),
            str(item.get("karar_no") or "").strip(),
            str(item.get("daire") or "").strip(),
        )
        if key != ("", "", "") and key in seen:
            continue
        if key != ("", "", ""):
            seen.add(key)
        out.append(item)
    return out


def main() -> None:
    import os

    transport = os.environ.get("HUKUK_MCP_TRANSPORT", "stdio").strip().lower()
    if transport in {"http", "streamable-http", "sse"}:
        host = os.environ.get("HUKUK_MCP_HOST", "127.0.0.1").strip()
        port = int(os.environ.get("HUKUK_MCP_PORT", "8788"))
        t = "streamable-http" if transport in {"http", "streamable-http"} else "sse"
        mcp.run(transport=t, host=host, port=port, path="/mcp")
    else:
        mcp.run()


if __name__ == "__main__":
    main()
