"""Dilekçe iskeletleri — metni model yazar, MCP yalnızca şablon verir."""

from __future__ import annotations

from typing import Any

TUR_ETIKET = {
    "dava": "DAVA DİLEKÇESİ",
    "cevap": "CEVAP DİLEKÇESİ",
    "islah": "ISLAH DİLEKÇESİ",
    "istinaf": "İSTİNAF DİLEKÇESİ",
    "temyiz": "TEMYİZ DİLEKÇESİ",
    "icra_itiraz": "İCRA İTİRAZ DİLEKÇESİ",
}

VALID_TURLER = tuple(TUR_ETIKET)


def dilekce_taslagi(
    tur: str,
    *,
    mahkeme: str = "",
    davaci: str = "",
    davali: str = "",
    konu: str = "",
    dosya_no: str = "",
    uslup_notlari: str = "",
) -> dict[str, Any]:
    key = tur.strip().lower().replace("ı", "i")
    aliases = {
        "dava_dilekcesi": "dava",
        "cevap_dilekcesi": "cevap",
        "ıslah": "islah",
        "icra": "icra_itiraz",
        "itiraz": "icra_itiraz",
    }
    key = aliases.get(key, key)
    if key not in TUR_ETIKET:
        return {
            "error": f"Geçersiz tür: {tur}. Kullanın: {', '.join(VALID_TURLER)}",
        }
    title = TUR_ETIKET[key]
    markdown = f"""T.C.
{mahkeme or '[MAHKEME ADI]'}

Dosya No : {dosya_no or '[Esas No]'}

DAVACI / TALEP EDEN : {davaci or '[Ad Soyad / Unvan]'}
VEKİLİ               : [Avukat Ad Soyad, Baro, Sicil]
DAVALI / KARŞI TARAF : {davali or '[Ad Soyad / Unvan]'}

KONU : {konu or '[Kısa konu]'}

AÇIKLAMALAR
-----------
1. [Olay ve olgular, tarih sırasıyla]
2. [Deliller ve dayanak belgeler]
3. [İlgili mevzuat maddeleri — search_mevzuat / get_mevzuat_content ile doğrulayın]
4. [İçtihat — search_karar / get_karar ile esas ve karar numarasını yazın; uydurmayın]

HUKUKİ SEBEPLER
---------------
[TMK / HMK / TBK / ilgili kanun maddeleri]

DELİLLER
---------
1. [ ]
2. [ ]

SONUÇ VE TALEP
---------------
Yukarıda açıklanan nedenlerle;
1. [Asıl talep]
2. [Vekalet ücreti ve yargılama giderleri]

Tarih:

[Avukat Ad Soyad]
[Baro / Sicil]
"""
    if uslup_notlari.strip():
        markdown += "\n\nÜSLUP (yerel örneklerinize uyun)\n----------------\n" + uslup_notlari.strip() + "\n"
    uyari = (
        f"{title} taslağıdır. Göndermeden önce vekil inceler. "
        "Bu metin hukuki tavsiye değildir. Atıflar MCP araçlarıyla doğrulanmalıdır."
    )
    return {
        "tur": key,
        "baslik": title,
        "markdown": markdown.strip() + "\n",
        "uyari": uyari,
        "uslup_uygulandi": bool(uslup_notlari.strip()),
        "bolumler": [
            "mahkeme",
            "taraflar",
            "konu",
            "aciklamalar",
            "hukuki_sebepler",
            "deliller",
            "sonuc_ve_talep",
        ],
    }
