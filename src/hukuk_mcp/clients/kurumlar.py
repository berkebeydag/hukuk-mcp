"""Kurum kararları: KİK, Rekabet, Sayıştay, KVKK, BDDK, BTK, GİB, Sigorta Tahkim, Uyuşmazlık."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from hukuk_mcp.http import HttpClient, RateLimitError, TokenBucket
from hukuk_mcp.markdown_util import bytes_to_markdown, html_to_markdown, paginate

logger = logging.getLogger(__name__)

KURUMLAR = (
    "kik",
    "rekabet",
    "sayistay",
    "kvkk",
    "bddk",
    "btk",
    "gib",
    "sigorta_tahkim",
    "uyusmazlik",
)

EKAP = "https://ekap.kik.gov.tr"
KIK_SORGU = f"{EKAP}/EKAP/Vatandas/KurulKararSorgu.aspx"
KIK_BTN_ARA = "ctl00$ContentPlaceHolder1$btnAra"
KIK_RADIO = "ctl00$ContentPlaceHolder1$kurulKararTip"
KIK_TXT_NO = "ctl00$ContentPlaceHolder1$txtKararNo"
KIK_TXT_METIN = "ctl00$ContentPlaceHolder1$txtKararMetni"
KIK_DDL_YIL = "ctl00$ContentPlaceHolder1$ddlYil"
KIK_TIP = {
    "": "rbUyusmazlik",
    "uyusmazlik": "rbUyusmazlik",
    "uyuşmazlık": "rbUyusmazlik",
    "duzenleyici": "rbDuzenleyici",
    "düzenleyici": "rbDuzenleyici",
    "mahkeme": "rbMahkeme",
}
KARAR_NO_RE = re.compile(r"\d{4}/[\w.]+-\d+")
POSTBACK_RE = re.compile(r"__doPostBack\(\s*'([^']+)'\s*,\s*'([^']*)'\s*\)")
REKABET = "https://www.rekabet.gov.tr"
SAYISTAY = "https://www.sayistay.gov.tr"
KVKK = "https://www.kvkk.gov.tr"
BDDK = "https://www.bddk.org.tr"
BTK = "https://www.btk.tr"
GIB = "https://gib.gov.tr"
SIGORTA = "https://www.sigortatahkim.org"
UYUSMAZLIK = "https://kararlar.uyusmazlik.gov.tr"
DDG = "https://html.duckduckgo.com/html/"


def _rate(exc: RateLimitError) -> dict[str, Any]:
    return {"error": "rate_limit", "retry_after": exc.retry_after, "message": str(exc)}


def _hidden(html: str) -> dict[str, str]:
    soup = BeautifulSoup(html, "lxml")
    fields: dict[str, str] = {}
    for inp in soup.find_all("input"):
        name = inp.get("name")
        if not name:
            continue
        itype = (inp.get("type") or "text").lower()
        if itype in {"submit", "image", "button"}:
            continue
        fields[name] = inp.get("value") or ""
    return fields


def _aspnet_fields(html: str) -> dict[str, str]:
    """ASP.NET formu: gizli alanlar, seçili radio/select. Login submit yok."""
    soup = BeautifulSoup(html, "lxml")
    fields: dict[str, str] = {}
    for inp in soup.find_all("input"):
        name = inp.get("name")
        if not name:
            continue
        itype = (inp.get("type") or "text").lower()
        if itype in {"submit", "image", "button", "file"}:
            continue
        if itype == "radio":
            if inp.has_attr("checked"):
                fields[name] = inp.get("value") or ""
            continue
        if itype == "checkbox":
            if inp.has_attr("checked"):
                fields[name] = inp.get("value") or "on"
            continue
        fields[name] = inp.get("value") or ""
    for sel in soup.find_all("select"):
        name = sel.get("name")
        if not name:
            continue
        selected = sel.find("option", selected=True)
        fields[name] = (selected.get("value") if selected else "") or ""
    return fields


def kik_split_query(phrase: str, karar_no: str = "") -> tuple[str, str]:
    """Karar no varsa metin aramasını ezme; '2025/UH.II-1801' numaraya gider."""
    no = (karar_no or "").strip()
    metin = (phrase or "").strip()
    if not no:
        found = KARAR_NO_RE.search(metin)
        if found and found.group(0) == metin:
            return metin, ""
    if no:
        found = KARAR_NO_RE.search(no)
        return (found.group(0) if found else no), ""
    return "", metin


def kik_radio(karar_turu: str) -> str:
    key = (karar_turu or "").strip().lower()
    return KIK_TIP.get(key, "rbUyusmazlik")


def _year_from_karar_no(karar_no: str) -> str:
    match = KARAR_NO_RE.search(karar_no or "")
    return match.group(0)[:4] if match else ""


def _ddl_has(html: str, name: str, value: str) -> bool:
    soup = BeautifulSoup(html, "lxml")
    sel = soup.find("select", attrs={"name": name})
    if not sel:
        return False
    return any((opt.get("value") or "") == value for opt in sel.find_all("option"))


def parse_kik_grid(html: str) -> tuple[list[dict[str, Any]], int]:
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", id="grdKurulKararSorguSonuc")
    docs: list[dict[str, Any]] = []
    total = 0
    blob = soup.get_text(" ", strip=True)
    found = re.search(r"Toplam\s+Kayıt\s+Sayısı:\s*(\d+)", blob, re.I)
    if found:
        total = int(found.group(1))
    if not table:
        return docs, total
    for tr in table.find_all("tr"):
        kno_el = tr.find("span", id="lblKno")
        if not kno_el:
            continue
        karar_no = kno_el.get_text(strip=True)
        if not karar_no:
            continue
        tarih_el = tr.find("span", id="lblKtar")
        idare = tr.find("span", id="lblIdare")
        sikayetci = tr.find("span", id="lblSikayetci")
        ihale = tr.find("span", id="lblIhale")
        preview = ""
        for a in tr.find_all("a", href=True):
            if "btnOnizle" in a["href"]:
                match = POSTBACK_RE.search(a["href"])
                if match:
                    preview = match.group(1)
                    break
        tarih = tarih_el.get_text(strip=True) if tarih_el else ""
        idare_txt = idare.get_text(strip=True) if idare else ""
        baslik_parts = [karar_no]
        if tarih:
            baslik_parts.append(tarih)
        if idare_txt:
            baslik_parts.append(idare_txt)
        docs.append(
            {
                "document_id": f"kik:{karar_no}",
                "baslik": " | ".join(baslik_parts),
                "karar_no": karar_no,
                "karar_tarihi": tarih,
                "idare": idare_txt,
                "basvuru_sahibi": sikayetci.get_text(strip=True) if sikayetci else "",
                "ihale": ihale.get_text(strip=True) if ihale else "",
                "onizle_target": preview,
                "url": KIK_SORGU,
            }
        )
    return docs, total or len(docs)


def kik_pager_target(html: str, page: int) -> tuple[str, str] | None:
    if page <= 1:
        return None
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", id="grdKurulKararSorguSonuc")
    if not table:
        return None
    wanted = str(page)
    for a in table.find_all("a", href=True):
        if a.get_text(strip=True) != wanted:
            continue
        match = POSTBACK_RE.search(a["href"])
        if match:
            return match.group(1), match.group(2)
    return None


def kik_iframe_url(html: str, base: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    iframe = soup.find("iframe", src=True)
    if not iframe:
        return ""
    return urljoin(base, iframe["src"])


class KurumClient:
    def __init__(self) -> None:
        self.http = HttpClient(timeout=45.0)
        self.insecure = HttpClient(timeout=45.0, verify=False)
        self.ekap = HttpClient(
            timeout=45.0,
            legacy_tls=True,
            bucket=TokenBucket(1.5),
            extra_headers={
                "Origin": EKAP,
                "Referer": KIK_SORGU,
            },
        )
        self.rekabet_http = HttpClient(
            timeout=45.0,
            verify=False,
            bucket=TokenBucket(1.5),
            extra_headers={
                "Referer": f"{REKABET}/tr/Kararlar",
            },
        )

    async def aclose(self) -> None:
        await self.http.aclose()
        await self.insecure.aclose()
        await self.ekap.aclose()
        await self.rekabet_http.aclose()

    async def search(
        self,
        kurum: str,
        phrase: str,
        *,
        page: int = 1,
        karar_turu: str = "",
        extra: str = "",
        karar_no: str = "",
    ) -> dict[str, Any]:
        key = (kurum or "").strip().lower()
        if key not in KURUMLAR:
            return {"error": f"Geçersiz kurum: {kurum}. Kullanın: {', '.join(KURUMLAR)}"}
        try:
            if key == "kik":
                result = await self._search_kik(
                    phrase, page=page, karar_turu=karar_turu, karar_no=karar_no or extra
                )
            elif key == "rekabet":
                result = await self._search_rekabet(phrase, page=page)
            elif key == "sayistay":
                result = await self._search_sayistay(phrase, page=page, karar_turu=karar_turu)
            elif key == "kvkk":
                result = await self._search_kvkk(phrase)
            elif key == "bddk":
                result = await self._search_bddk(phrase)
            elif key == "btk":
                result = await self._search_btk(phrase, page=page)
            elif key == "gib":
                result = await self._search_gib(phrase, page=page, extra=extra or karar_no)
            elif key == "sigorta_tahkim":
                result = await self._search_sigorta(phrase)
            else:
                result = await self._search_uyusmazlik(phrase, page=page)
        except RateLimitError as exc:
            return _rate(exc)
        except Exception as exc:
            logger.warning("kurum search %s: %s", key, exc)
            return {"error": str(exc), "kurum": key, "documents": []}
        result["kurum"] = key
        result.setdefault("page", page)
        return result

    async def get(self, kurum: str, document_id: str, page: int = 1) -> dict[str, Any]:
        key = (kurum or "").strip().lower()
        doc_id = (document_id or "").strip()
        if ":" in doc_id and doc_id.split(":", 1)[0].lower() in KURUMLAR:
            key, doc_id = doc_id.split(":", 1)
        if key not in KURUMLAR:
            return {"error": f"Geçersiz kurum: {kurum}"}
        try:
            if key == "kik":
                body = await self._get_kik(doc_id)
            elif key == "rekabet":
                body = await self._get_rekabet(doc_id)
            elif key == "sayistay":
                body = await self._get_sayistay(doc_id)
            elif key == "kvkk":
                body = await self._get_html_page(
                    doc_id if doc_id.startswith("http") else urljoin(KVKK + "/", doc_id),
                    client=self.insecure,
                )
            elif key == "bddk":
                url = doc_id if doc_id.startswith("http") else f"{BDDK}/Mevzuat/DokumanGetir/{doc_id}"
                body = await self._get_bytes_md(url, client=self.insecure)
            elif key == "btk":
                if not doc_id.startswith(("https://www.btk.gov.tr/", "https://www.btk.tr/")):
                    return {"error": "BTK belgesi btk.gov.tr / btk.tr PDF URL'si olmalı."}
                body = await self._get_bytes_md(doc_id)
            elif key == "gib":
                body = await self._get_gib(doc_id)
            elif key == "sigorta_tahkim":
                body = await self._get_sigorta(doc_id)
            else:
                if "uyusmazlik.gov.tr" not in doc_id.lower() and "/uploads/" not in doc_id.lower():
                    return {"error": "Uyuşmazlık belgesi resmi PDF URL'si olmalı."}
                body = await self._get_bytes_md(doc_id, client=self.insecure)
        except RateLimitError as exc:
            return _rate(exc)
        except Exception as exc:
            logger.warning("kurum get %s: %s", key, exc)
            return {"error": str(exc), "kurum": key, "document_id": document_id}
        if body.get("error"):
            return {"kurum": key, "document_id": document_id, **body}
        markdown = body.get("markdown") or ""
        return {
            "kurum": key,
            "document_id": document_id,
            "source_url": body.get("source_url", ""),
            **paginate(markdown, page),
        }

    async def health(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        probes = (
            ("kik", lambda: self._search_kik("2025/UH.II-1801")),
            ("rekabet", lambda: self._search_rekabet("birlesme")),
            ("sayistay", lambda: self._search_sayistay("ihale")),
            ("kvkk", lambda: self._search_kvkk("kurul")),
            ("bddk", lambda: self._search_bddk("banka")),
            ("btk", lambda: self._search_btk("karar", page=1)),
            ("gib", lambda: self._search_gib("kdv", page=1)),
            ("sigorta_tahkim", lambda: self._search_sigorta("karar")),
            ("uyusmazlik", lambda: self._search_uyusmazlik("gorev")),
        )
        for name, fn in probes:
            try:
                result = await fn()
                docs = result.get("documents") or []
                status = "healthy" if docs else ("degraded" if result.get("error") else "empty")
                out[name] = {
                    "status": status,
                    "n": len(docs),
                    "error": result.get("error"),
                    "note": (result.get("note") or "")[:120] or None,
                }
            except Exception as exc:
                out[name] = {"status": "unhealthy", "reason": str(exc)}
        return out

    # --- KİK (kamu EKAP formu; ekapv2 AES imza kopyalanmaz) ---

    def _kik_fill(self, html: str, *, karar_no: str, metin: str, karar_turu: str) -> dict[str, str]:
        fields = _aspnet_fields(html)
        fields[KIK_RADIO] = kik_radio(karar_turu)
        fields[KIK_TXT_NO] = karar_no
        fields[KIK_TXT_METIN] = metin
        year = _year_from_karar_no(karar_no)
        if year and _ddl_has(html, KIK_DDL_YIL, year):
            fields[KIK_DDL_YIL] = year
        elif KIK_DDL_YIL not in fields:
            fields[KIK_DDL_YIL] = "0"
        fields["__EVENTTARGET"] = KIK_BTN_ARA
        fields["__EVENTARGUMENT"] = ""
        return fields

    async def _kik_postback(self, html: str, target: str, argument: str = "") -> tuple[int, str]:
        fields = _aspnet_fields(html)
        fields["__EVENTTARGET"] = target
        fields["__EVENTARGUMENT"] = argument
        return await self.ekap.post_form(KIK_SORGU, fields)

    async def _search_kik(
        self,
        phrase: str,
        page: int = 1,
        karar_turu: str = "",
        karar_no: str = "",
    ) -> dict[str, Any]:
        no, metin = kik_split_query(phrase, karar_no)
        status, html = await self.ekap.get_html(KIK_SORGU)
        if status != 200 or not html or "<html" not in html.lower():
            return {
                "documents": [],
                "total": 0,
                "note": "EKAP arama sayfası açılamadı (TLS/SSL). Elle: " + KIK_SORGU,
                "kaynak_url": KIK_SORGU,
            }
        fields = self._kik_fill(html, karar_no=no, metin=metin, karar_turu=karar_turu)
        status, html = await self.ekap.post_form(KIK_SORGU, fields)
        if status != 200:
            return {"documents": [], "total": 0, "error": f"EKAP HTTP {status}", "kaynak_url": KIK_SORGU}
        if page > 1:
            pager = kik_pager_target(html, page)
            if not pager:
                docs, total = parse_kik_grid(html)
                for doc in docs:
                    doc.pop("onizle_target", None)
                return {
                    "documents": docs,
                    "total": total,
                    "page": 1,
                    "kaynak_url": KIK_SORGU,
                    "note": f"EKAP sayfa {page} pager'da yok; 1. sayfa döndü. Karar no ile daraltın.",
                }
            status, html = await self._kik_postback(html, pager[0], pager[1])
            if status != 200:
                return {"documents": [], "total": 0, "error": f"EKAP sayfa HTTP {status}", "kaynak_url": KIK_SORGU}
        docs, total = parse_kik_grid(html)
        if not docs:
            return {
                "documents": [],
                "total": 0,
                "kaynak_url": KIK_SORGU,
                "note": (
                    "EKAP sonuç yok. Karar numarasını 2025/UH.II-1801 biçiminde yazın "
                    "veya Karar Metni'ne tırnaklı ifade deneyin. Elle: " + KIK_SORGU
                ),
            }
        for doc in docs:
            doc.pop("onizle_target", None)
        return {
            "documents": docs,
            "total": total,
            "page": page,
            "kaynak_url": KIK_SORGU,
            "note": "Tam metin için get_kurum(document_id). KararId oturuma bağlıdır; karar_no kullanın.",
        }

    async def _get_kik(self, document_id: str) -> dict[str, Any]:
        raw = (document_id or "").strip()
        if raw.startswith("http") and "KararId=" in raw:
            status, html = await self.ekap.get_html(raw)
            if status == 200 and "KAMU İHALE" in html:
                return {"markdown": html_to_markdown(html), "source_url": raw}
        found = KARAR_NO_RE.search(raw)
        no = found.group(0) if found else ""
        if not no:
            return {
                "error": (
                    "KİK tam metin için karar numarası gerekir (örn. 2025/UH.II-1801). "
                    "EKAP KararId oturuma bağlıdır, saklanmaz."
                ),
                "source_url": KIK_SORGU,
            }
        status, html = await self.ekap.get_html(KIK_SORGU)
        if status != 200 or not html:
            return {"error": "EKAP arama sayfası açılamadı.", "source_url": KIK_SORGU}
        fields = self._kik_fill(html, karar_no=no, metin="", karar_turu="uyusmazlik")
        status, html = await self.ekap.post_form(KIK_SORGU, fields)
        if status != 200:
            return {"error": f"EKAP HTTP {status}", "source_url": KIK_SORGU}
        docs, _ = parse_kik_grid(html)
        if not docs:
            for tip in ("duzenleyici", "mahkeme"):
                status, html0 = await self.ekap.get_html(KIK_SORGU)
                if status != 200:
                    break
                fields = self._kik_fill(html0, karar_no=no, metin="", karar_turu=tip)
                status, html = await self.ekap.post_form(KIK_SORGU, fields)
                docs, _ = parse_kik_grid(html)
                if docs:
                    break
        if not docs:
            return {
                "error": f"EKAP {no} için satır bulamadı.",
                "source_url": KIK_SORGU,
            }
        row = next((d for d in docs if d.get("karar_no") == no), docs[0])
        target = row.get("onizle_target") or ""
        if not target:
            return {"error": "EKAP önizleme düğmesi yok.", "source_url": KIK_SORGU}
        status, preview = await self._kik_postback(html, target)
        if status != 200:
            return {"error": f"EKAP önizleme HTTP {status}", "source_url": KIK_SORGU}
        goster = kik_iframe_url(preview, KIK_SORGU)
        if not goster:
            return {"error": "EKAP karar iframe'i yok.", "source_url": KIK_SORGU}
        status, body = await self.ekap.get_html(goster)
        if status != 200 or not body:
            return {"error": f"KİK belge alınamadı (HTTP {status}).", "source_url": goster}
        return {"markdown": html_to_markdown(body), "source_url": goster, "karar_no": no}

    # --- Rekabet ---

    async def _search_rekabet(self, phrase: str, page: int = 1) -> dict[str, Any]:
        # Sertifika + WAF: önce ana sayfa cookie, sonra arama. Origin/Referer zorunlu değil.
        params = {"PdfText": phrase, "sayfaAdi": "", "page": str(page)}
        await self.rekabet_http.get_html(f"{REKABET}/tr/Kararlar")
        status, html = await self.rekabet_http.get_html(f"{REKABET}/tr/Kararlar", params=params)
        if status == 418:
            await asyncio.sleep(1.5)
            await self.rekabet_http.get_html(f"{REKABET}/")
            status, html = await self.rekabet_http.get_html(f"{REKABET}/tr/Kararlar", params=params)
        if status != 200:
            fallback = await self._search_site(phrase, domain="rekabet.gov.tr", kurum="rekabet")
            fallback.update(
                {
                    "error": f"Rekabet HTTP {status}",
                    "kaynak_url": f"{REKABET}/tr/Kararlar",
                    "note": "WAF/TLS. Elle: https://www.rekabet.gov.tr/tr/Kararlar",
                }
            )
            return fallback
        soup = BeautifulSoup(html, "lxml")
        total = 0
        pager = soup.find("div", class_="yazi01")
        if pager:
            match = re.search(r"Toplam\s*:\s*(\d+)", pager.get_text(" ", strip=True))
            if match:
                total = int(match.group(1))
        docs = []
        seen: set[str] = set()
        container = soup.find("div", id="kararList") or soup
        for a in container.find_all("a", href=True):
            href = a["href"]
            if "kararId=" not in href:
                continue
            if "KararlaIlgiliDavalar" in href:
                continue
            qs = parse_qs(urlparse(href).query)
            kid = (qs.get("kararId") or [""])[0]
            if not kid or kid in seen:
                continue
            seen.add(kid)
            table = a.find_parent("table")
            blob = table.get_text(" | ", strip=True) if table else a.get_text(" ", strip=True)
            docs.append(
                {
                    "document_id": f"rekabet:{kid}",
                    "baslik": blob[:300],
                    "url": urljoin(REKABET, f"/Karar?kararId={kid}"),
                }
            )
        return {"documents": docs, "total": total or len(docs), "page": page}

    async def _get_rekabet(self, karar_id: str) -> dict[str, Any]:
        landing = f"{REKABET}/Karar?kararId={karar_id}"
        status, html = await self.rekabet_http.get_html(landing)
        if status != 200:
            return {"error": f"Rekabet sayfası HTTP {status}", "source_url": landing}
        soup = BeautifulSoup(html, "lxml")
        pdf = None
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if href.lower().endswith(".pdf") or "pdf" in href.lower():
                pdf = urljoin(REKABET, href)
                break
        if pdf:
            data = await self.rekabet_http.get_bytes(pdf)
            if data:
                return {"markdown": bytes_to_markdown(data, "application/pdf"), "source_url": pdf}
        return {"markdown": html_to_markdown(html), "source_url": landing}

    # --- Sayıştay ---

    async def _search_sayistay(self, phrase: str, page: int = 1, karar_turu: str = "") -> dict[str, Any]:
        tur = (karar_turu or "genel_kurul").strip().lower()
        mapping = {
            "genel_kurul": ("/KararlarGenelKurul", "/KararlarGenelKurul/DataTablesList", "KararlarGenelKurulAra.KARARTAMAMI"),
            "temyiz": ("/KararlarTemyiz", "/KararlarTemyiz/DataTablesList", "KararlarTemyizAra.KARARTAMAMI"),
            "temyiz_kurulu": ("/KararlarTemyiz", "/KararlarTemyiz/DataTablesList", "KararlarTemyizAra.KARARTAMAMI"),
            "daire": ("/KararlarDaire", "/KararlarDaire/DataTablesList", "KararlarDaireAra.KARARTAMAMI"),
        }
        if tur not in mapping:
            tur = "genel_kurul"
        page_path, list_path, text_field = mapping[tur]
        kaynak = f"{SAYISTAY}{page_path}"
        # Bu ağda HTTPS TLS handshake reset olabiliyor; insecure de denenecek.
        status, html = await self.insecure.get_html(kaynak)
        if status != 200 or not html:
            fallback = await self._search_site(phrase, domain="sayistay.gov.tr", kurum="sayistay")
            fallback.update(
                {
                    "error": f"Sayıştay HTTPS erişilemedi (HTTP {status}; TLS reset/WAF).",
                    "kaynak_url": kaynak,
                    "note": "Tarayıcıdan açın. site:sayistay.gov.tr yedek sonuçlar eklendi.",
                }
            )
            return fallback
        if "Kısıtlanmıştır" in html or "sto-idd" in html:
            html_docs = _sayistay_from_html(html, SAYISTAY, page_path, tur, phrase)
            fallback = await self._search_site(phrase, domain="sayistay.gov.tr", kurum="sayistay")
            docs = html_docs or fallback.get("documents") or []
            return {
                "documents": docs,
                "total": len(docs),
                "error": "Sayıştay WAF / cookie kapısı arama POST'unu engelliyor.",
                "kaynak_url": kaynak,
                "note": "Tarayıcıdan arayın; yedek linkler eklendi.",
            }
        token = ""
        soup = BeautifulSoup(html, "lxml")
        csrf = soup.find("input", attrs={"name": "__RequestVerificationToken"})
        if csrf:
            token = csrf.get("value") or ""
        start = max(page - 1, 0) * 10
        form: list[tuple[str, str]] = [
            ("draw", "1"),
            ("start", str(start)),
            ("length", "10"),
            ("search[value]", ""),
            ("search[regex]", "false"),
            (text_field, phrase),
            ("__RequestVerificationToken", token),
        ]
        status, body = await self.insecure.post_form(f"{SAYISTAY}{list_path}", form)
        if status == 418 or status == 0 or "Kısıtlanmıştır" in (body or ""):
            html_docs = _sayistay_from_html(html, SAYISTAY, page_path, tur, phrase)
            fallback = await self._search_site(phrase, domain="sayistay.gov.tr", kurum="sayistay")
            docs = html_docs or fallback.get("documents") or []
            return {
                "documents": docs,
                "total": len(docs),
                "page": page,
                "error": f"Sayıştay DataTablesList engellendi (HTTP {status}).",
                "note": "GET/yedek sonuçlar döndü. Tam arama: " + kaynak,
                "kaynak_url": kaynak,
            }
        if status != 200:
            return {"documents": [], "error": f"Sayıştay liste HTTP {status}", "kaynak_url": kaynak}
        try:
            import json

            payload = json.loads(body)
        except Exception:
            return {"documents": [], "error": "Sayıştay JSON çözülemedi.", "kaynak_url": kaynak}
        rows = payload.get("data") or []
        docs = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            rid = str(row.get("ID") or row.get("id") or row.get("Id") or "")
            docs.append(
                {
                    "document_id": f"sayistay:{tur}:{rid}",
                    "karar_no": row.get("KARARNO") or row.get("KARARNOSTR"),
                    "karar_tarihi": row.get("KARARTARIH") or row.get("KARARTARIHSTR"),
                    "ozet": row.get("KARAROZETI") or row.get("OZET") or "",
                    "url": f"{SAYISTAY}{page_path}/Detay/{rid}/" if rid else "",
                }
            )
        return {"documents": docs, "total": payload.get("recordsTotal") or len(docs), "page": page}

    async def _get_sayistay(self, document_id: str) -> dict[str, Any]:
        tur = "genel_kurul"
        rid = document_id
        parts = document_id.split(":")
        if len(parts) >= 2:
            tur, rid = parts[0], parts[-1]
        if document_id.startswith("http"):
            url = document_id
        else:
            path = {
                "genel_kurul": "KararlarGenelKurul",
                "temyiz": "KararlarTemyiz",
                "temyiz_kurulu": "KararlarTemyiz",
                "daire": "KararlarDaire",
            }.get(tur, "KararlarGenelKurul")
            url = f"{SAYISTAY}/{path}/Detay/{rid}/"
        status, html = await self.insecure.get_html(url)
        if status != 200:
            return {
                "error": f"Sayıştay belge HTTP {status} (TLS reset olabilir).",
                "source_url": url,
                "note": "Tarayıcıdan açın.",
            }
        return {"markdown": html_to_markdown(html), "source_url": url}

    # --- BDDK / KVKK site araması ---

    async def _search_bddk(self, phrase: str) -> dict[str, Any]:
        docs: list[dict[str, Any]] = []
        seen: set[str] = set()
        needle = (phrase or "").lower()
        # Ana /Mevzuat sadece kategori listesi; kararlar Liste/55-56 altında.
        list_paths = (
            "/Mevzuat/Liste/55",  # RG'de yayımlanan kurul kararları
            "/Mevzuat/Liste/56",  # RG'de yayımlanmayan
            "/Mevzuat/Liste/50",
            "/Mevzuat/Liste/49",
        )
        for path in list_paths:
            status, html = await self.insecure.get_html(f"{BDDK}{path}")
            if status != 200:
                continue
            soup = BeautifulSoup(html, "lxml")
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if "DokumanGetir" not in href and "EkGetir" not in href:
                    continue
                text = a.get_text(" ", strip=True)
                if a.get("class") and "detayliGor" in (a.get("class") or []):
                    continue
                blob = (text + " " + href).lower()
                if needle and needle not in blob:
                    continue
                full = urljoin(BDDK, href)
                if full in seen:
                    continue
                seen.add(full)
                match = re.search(r"(?:DokumanGetir|EkGetir)/(\d+)", full)
                did = match.group(1) if match else full
                docs.append({"document_id": f"bddk:{did}", "baslik": text or full, "url": full})
            if len(docs) >= 25:
                break
        if docs:
            return {
                "documents": docs[:25],
                "total": len(docs),
                "kaynak_url": f"{BDDK}/Mevzuat/Liste/55",
            }
        return await self._search_site(phrase, domain="bddk.org.tr", kurum="bddk")

    async def _search_kvkk(self, phrase: str) -> dict[str, Any]:
        docs: list[dict[str, Any]] = []
        seen: set[str] = set()
        needle = (phrase or "").lower()
        seeds = [
            f"{KVKK}/",
            f"{KVKK}/Icerik/5255/Kurul-Kararlari",
            f"{KVKK}/Icerik/1990/Kurul-Karar-Ozetleri",
            f"{KVKK}/Icerik/2048/Kurul-Kararlari",
        ]
        listing_pages: list[str] = []
        for url in seeds:
            status, html = await self.insecure.get_html(url)
            if status != 200:
                continue
            soup = BeautifulSoup(html, "lxml")
            for a in soup.find_all("a", href=True):
                href = urljoin(KVKK, a["href"])
                text = a.get_text(" ", strip=True)
                if "/Icerik/" not in href:
                    continue
                if any(tok in (text + href).lower() for tok in ("karar", "kurul")):
                    listing_pages.append(href)
                blob = (text + " " + href).lower()
                if needle and needle not in blob:
                    continue
                if href in seen:
                    continue
                seen.add(href)
                docs.append({"document_id": f"kvkk:{href}", "baslik": text or href, "url": href})
        for url in listing_pages[:8]:
            if url in seeds:
                continue
            status, html = await self.insecure.get_html(url)
            if status != 200:
                continue
            soup = BeautifulSoup(html, "lxml")
            for a in soup.find_all("a", href=True):
                href = urljoin(KVKK, a["href"])
                if "/Icerik/" not in href:
                    continue
                text = a.get_text(" ", strip=True)
                blob = (text + " " + href).lower()
                if needle and needle not in blob:
                    continue
                if href in seen:
                    continue
                seen.add(href)
                docs.append({"document_id": f"kvkk:{href}", "baslik": text or href, "url": href})
        if docs:
            return {"documents": docs[:25], "total": len(docs), "kaynak_url": KVKK}
        return await self._search_site(phrase, domain="kvkk.gov.tr/Icerik", kurum="kvkk")

    async def _search_site(self, phrase: str, *, domain: str, kurum: str) -> dict[str, Any]:
        query = f"site:{domain} {phrase}"
        status, html = await self.http.post_form(DDG, {"q": query})
        if status not in (200, 202) or not html:
            return {"documents": [], "error": f"Arama HTTP {status}", "note": f"Elle: {domain}"}
        soup = BeautifulSoup(html, "lxml")
        docs = []
        seen: set[str] = set()
        for a in soup.find_all("a", href=True):
            href = a.get("href") or ""
            title = a.get_text(" ", strip=True)
            real = _ddg_url(href)
            if not real or domain.split("/")[0] not in real:
                continue
            if real in seen:
                continue
            seen.add(real)
            docs.append({"document_id": f"{kurum}:{real}", "baslik": title or real, "url": real})
        return {"documents": docs[:15], "total": len(docs)}

    # --- BTK ---

    async def _search_btk(self, phrase: str, page: int = 1) -> dict[str, Any]:
        params = {"page": str(max(page, 1)), "limit": "10", "locale": "tr"}
        if phrase:
            params["search"] = phrase
        payload = await self.http.get_json(f"{BTK}/api/content/board-decisions", params=params)
        if payload.get("metadata", {}).get("FMTY") == "ERROR":
            return {"documents": [], "error": payload["metadata"].get("FMTE")}
        items = payload.get("data") or []
        if isinstance(items, dict):
            items = items.get("data") or []
        docs = []
        for item in items:
            if not isinstance(item, dict):
                continue
            data = item.get("data") if isinstance(item.get("data"), dict) else {}
            file_data = data.get("file_url") if isinstance(data.get("file_url"), dict) else {}
            pdf = file_data.get("url") or file_data.get("storageUrl") or ""
            docs.append(
                {
                    "document_id": f"btk:{pdf}" if pdf else f"btk:{item.get('id')}",
                    "baslik": item.get("title"),
                    "karar_no": data.get("decision_no"),
                    "karar_tarihi": data.get("decision_date"),
                    "url": pdf,
                }
            )
        meta = payload.get("meta") or {}
        return {
            "documents": docs,
            "total": meta.get("total") or len(docs),
            "page": page,
        }

    # --- GİB ---

    async def _search_gib(self, phrase: str, page: int = 1, extra: str = "") -> dict[str, Any]:
        body: dict[str, Any] = {"status": 2, "deleted": False, "ktype": 99}
        term = " ".join(x for x in (phrase, extra) if x).strip()
        if term:
            body["title"] = term
            body["kanunNo"] = term
            body["description"] = term
        params = {
            "page": max(page - 1, 0),
            "size": 10,
            "sortFieldName": "ozelgeTarih",
            "sortType": "DESC",
        }
        payload = await self.http.post_json(f"{GIB}/api/gibportal/mevzuat/ozelge/list", body, params=params)
        if payload.get("metadata", {}).get("FMTY") == "ERROR":
            return {"documents": [], "error": payload["metadata"].get("FMTE")}
        container = payload.get("resultContainer") or {}
        docs = []
        for item in container.get("content") or []:
            oid = item.get("id")
            docs.append(
                {
                    "document_id": f"gib:{oid}",
                    "baslik": item.get("title"),
                    "ozelge_no": item.get("ozelgeNo"),
                    "tarih": item.get("ozelgeTarih"),
                    "kanun": item.get("kanunTitle"),
                    "url": item.get("siteLink"),
                }
            )
        return {
            "documents": docs,
            "total": container.get("totalElements") or len(docs),
            "page": page,
        }

    async def _get_gib(self, document_id: str) -> dict[str, Any]:
        try:
            oid = int(document_id)
        except ValueError:
            return {"error": "GİB kimliği sayı olmalı."}
        payload = await self.http.post_json(
            f"{GIB}/api/gibportal/mevzuat/ozelge/list",
            {"status": 2, "deleted": False, "ktype": 99, "id": oid},
            params={"page": 0, "size": 1},
        )
        container = payload.get("resultContainer") or {}
        items = container.get("content") or []
        if not items:
            return {"error": f"Özelge {oid} bulunamadı."}
        item = items[0]
        html = item.get("description") or ""
        header = [
            f"# {item.get('title') or ''}",
            f"Sayı: {item.get('ozelgeNo') or '-'}",
            f"Tarih: {item.get('ozelgeTarih') or '-'}",
            f"Kanun: {item.get('kanunTitle') or '-'} ({item.get('kanunNo') or '-'})",
        ]
        md = "\n".join(header) + "\n\n" + html_to_markdown(html)
        return {"markdown": md, "source_url": item.get("siteLink") or ""}

    # --- Sigorta Tahkim ---

    async def _search_sigorta(self, phrase: str) -> dict[str, Any]:
        # Site TLS (UNEXPECTED_MESSAGE) sık kırılıyor; önce DDG, sonra bilinen PDF kalıbı.
        fallback = await self._search_site(phrase or "karar", domain="sigortatahkim.org", kurum="sigorta_tahkim")
        docs = list(fallback.get("documents") or [])
        seen = {d.get("url") for d in docs}
        needle = (phrase or "").lower()
        status, html = await self.insecure.get_html(SIGORTA)
        site_ok = status == 200 and bool(html)
        if site_ok:
            soup = BeautifulSoup(html, "lxml")
            for a in soup.find_all("a", href=True):
                href = a["href"]
                if "CmsFiles" not in href and not re.search(r"karar.*\.pdf", href, re.I):
                    continue
                if not href.lower().endswith(".pdf"):
                    continue
                text = a.get_text(" ", strip=True) or href
                if needle and needle not in (text + href).lower():
                    continue
                full = urljoin(SIGORTA, href)
                if full in seen:
                    continue
                seen.add(full)
                docs.append({"document_id": f"sigorta_tahkim:{full}", "baslik": text, "url": full})
        if not docs:
            for n in range(4, 30):
                name = f"karardrgs{n}.pdf"
                full = f"{SIGORTA}/content/CmsFiles/{name}"
                title = f"Hakem Karar Dergisi {n}"
                if needle and needle not in title.lower() and needle not in name:
                    continue
                docs.append(
                    {
                        "document_id": f"sigorta_tahkim:{full}",
                        "baslik": title,
                        "url": full,
                    }
                )
        out: dict[str, Any] = {
            "documents": docs[:20],
            "total": len(docs),
            "kaynak_url": SIGORTA,
        }
        if not site_ok:
            out["note"] = "Sigorta Tahkim TLS hatalı; arama motoru / dergi PDF yedeği kullanıldı."
        return out

    async def _get_sigorta(self, document_id: str) -> dict[str, Any]:
        url = document_id if document_id.startswith("http") else urljoin(SIGORTA + "/", document_id)
        return await self._get_bytes_md(url, client=self.insecure)

    # --- Uyuşmazlık ---

    async def _search_uyusmazlik(self, phrase: str, page: int = 1) -> dict[str, Any]:
        status, html = await self.insecure.get_html(f"{UYUSMAZLIK}/")
        if status != 200:
            return {"documents": [], "error": f"Uyuşmazlık HTTP {status}"}
        fields = _hidden(html)
        fields["txtSearch"] = phrase
        fields["rblSearchScope"] = "1"
        fields["btnSearch"] = "Ara"
        status, html = await self.insecure.post_form(f"{UYUSMAZLIK}/", fields)
        if status != 200:
            return {"documents": [], "error": f"Uyuşmazlık arama HTTP {status}"}
        if page > 1:
            fields = _hidden(html)
            fields["txtSearch"] = phrase
            fields["rblSearchScope"] = "1"
            fields["__EVENTTARGET"] = "GridView1"
            fields["__EVENTARGUMENT"] = f"Page${page}"
            status, html = await self.insecure.post_form(f"{UYUSMAZLIK}/", fields)
        soup = BeautifulSoup(html, "lxml")
        docs = []
        grid = soup.find("table", id="GridView1")
        if grid:
            for row in grid.find_all("tr")[1:]:
                cells = row.find_all("td")
                if len(cells) < 4:
                    continue
                link = cells[3].find("a", href=True)
                if not link:
                    continue
                href = link["href"]
                if href.lower().startswith("javascript:"):
                    continue
                full = urljoin(UYUSMAZLIK + "/", href)
                docs.append(
                    {
                        "document_id": f"uyusmazlik:{full}",
                        "esas_no": cells[0].get_text(strip=True),
                        "karar_no": cells[1].get_text(strip=True),
                        "karar_tarihi": cells[2].get_text(strip=True),
                        "url": full,
                    }
                )
        return {"documents": docs, "total": len(docs), "page": page}

    async def _get_html_page(self, url: str, client: HttpClient | None = None) -> dict[str, Any]:
        http = client or self.http
        status, html = await http.get_html(url)
        if status != 200:
            return {"error": f"HTTP {status}", "source_url": url}
        return {"markdown": html_to_markdown(html), "source_url": url}

    async def _get_bytes_md(self, url: str, client: HttpClient | None = None) -> dict[str, Any]:
        http = client or self.http
        data = await http.get_bytes(url)
        if not data:
            return {"error": "Belge boş veya indirilemedi.", "source_url": url}
        mime = "application/pdf" if url.lower().endswith(".pdf") or data[:4] == b"%PDF" else "text/html"
        return {"markdown": bytes_to_markdown(data, mime), "source_url": url}


def _ddg_url(href: str) -> str:
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    qs = parse_qs(parsed.query)
    if "uddg" in qs:
        return unquote(qs["uddg"][0])
    if parsed.netloc and "duckduckgo" not in parsed.netloc:
        return href
    return ""


def _sayistay_from_html(html: str, base: str, _page_path: str, tur: str, phrase: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    needle = (phrase or "").lower()
    docs: list[dict[str, Any]] = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "/Detay/" not in href:
            continue
        full = urljoin(base, href)
        match = re.search(r"/Detay/([^/]+)", href)
        rid = match.group(1) if match else ""
        text = a.get_text(" ", strip=True)
        row = a.find_parent("tr")
        blob = row.get_text(" ", strip=True) if row else text
        if needle and needle not in blob.lower():
            continue
        docs.append(
            {
                "document_id": f"sayistay:{tur}:{rid}" if rid else f"sayistay:{full}",
                "baslik": blob[:300],
                "url": full,
            }
        )
    return docs[:20]
