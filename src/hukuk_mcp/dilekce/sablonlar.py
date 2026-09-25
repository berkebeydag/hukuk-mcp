"""Dilekçe iskeletleri — tür bazlı format; asıl metni model yazar."""

from __future__ import annotations

from typing import Any

from hukuk_mcp.dilekce.atiflar import inject_atiflar, parse_atif_list

TUR_ETIKET = {
    "dava": "DAVA DİLEKÇESİ",
    "cevap": "CEVAP DİLEKÇESİ",
    "islah": "ISLAH DİLEKÇESİ",
    "istinaf": "İSTİNAF DİLEKÇESİ",
    "temyiz": "TEMYİZ DİLEKÇESİ",
    "icra_itiraz": "İCRA İTİRAZ DİLEKÇESİ",
}

VALID_TURLER = tuple(TUR_ETIKET)

_ALIASES = {
    "dava_dilekcesi": "dava",
    "cevap_dilekcesi": "cevap",
    "ıslah": "islah",
    "icra": "icra_itiraz",
    "itiraz": "icra_itiraz",
}

# Ortak yazım kuralları — modele JSON ile gider
_ORTAK_REHBER = [
    "Bu iskelet zorunludur. Mahkeme`NE, DAVACI/ADRES/VEKİLİ/DAVALI/KONU/DAVA DEĞERİ/AÇIKLAMALAR/DELİLLER/SONUÇ VE İSTEM sırasını ve sekme etiketlerini değiştirme.",
    "Olayları tarih sırasıyla, somut ve eksiksiz anlat; kısa madde işaretleriyle yetinme — her madde 2–6 cümle olsun.",
    "Mevzuat maddesini search_mevzuat / get_mevzuat_content ile doğrula; uydurma madde yazma. "
    "Şablonda HUKUKİ SEBEPLER / İÇTİHAT doluysa yalnızca bunları kullan.",
    "İçtihatta yalnızca search_karar / get_karar ile bulunan esas ve karar nosunu yaz; yoksa 'araştırılacak' de, uydurma.",
    "Delilleri iddia/savunma ile eşleştir (hangi belge hangi olguyu ispatlar).",
    "SONUÇ VE İSTEM net ve numaralı olsun. Kapanış cümlesi: vekaleten saygılarımızla arz ve talep ederiz. İmza sağda: Davacı Vekili ve Av. ad.",
    "Üslup notları varsa hitap, boşluk ve kapanışı onlara benzet; aksi halde resmi, ölçülü Türkçe kullan.",
    "Çıktıyı udf_yaz ile kaydetmeden önce vekil kontrolü gerektiğini belirt.",
]

_TUR_REHBER: dict[str, list[str]] = {
    "dava": [
        "Dava konusu, hukuki nitelendirme ve talep sonucunu baştan netleştir.",
        "Görev/yetki ve süreye ilişkin gerekçe varsa ayrı madde yap.",
        "Asıl talep + fer'i talepleri (nafaka, tazminat, tedbir vb.) ayrı numaralandır.",
    ],
    "cevap": [
        "Davacının her iddiasına kabul / kısmen kabul / red diye açık cevap ver.",
        "Ön itirazlar (görev, yetki, husumet, süre) varsa açıklamalardan önce yaz.",
        "Kabul edilenleri ve çekişmeli olguları ayır; karşı delilleri numaralandır.",
    ],
    "islah": [
        "Islah edilen kısmı (taraf, talep, olay, hukuki sebep) açıkça belirt.",
        "Önceki dilekçeye atıf yap; değişen metni eski/yeni karşılaştırarak yaz.",
        "Islahın HMK çerçevesinde süresinde ve kapsamda olduğunu gerekçelendir.",
    ],
    "istinaf": [
        "İlk derece kararının tarihi, esas/karar no ve tebliğ tarihini yaz.",
        "İstinaf sebeplerini (hukuka aykırılık, maddi hata, eksik inceleme) ayrı numaralarla açıkla.",
        "Kaldırma / bozma / yeniden esas hakkında inceleme taleplerini sonuçta net yaz.",
    ],
    "temyiz": [
        "İstinaf veya ilk derece karar künyesini (esas, karar, tarih, daire) eksiksiz yaz.",
        "Temyiz sebeplerini Yargıtay denetimine uygun hukuki aykırılık olarak formüle et.",
        "Onama / bozma / düzelterek onama taleplerinden hangisini istediğini sonuçta belirt.",
    ],
    "icra_itiraz": [
        "İcra dairesi, dosya/takip no ve ödeme emri tebliğ tarihini yaz.",
        "İtirazın süresi ve türünü (imza, borç, faiz, yetki vb.) belirt.",
        "Takibin durdurulması / iptali taleplerini sonuçta numaralandır.",
    ],
}


def _normalize_tur(tur: str) -> str | None:
    key = tur.strip().lower().replace("ı", "i")
    key = _ALIASES.get(key, key)
    return key if key in TUR_ETIKET else None


def _header_block(
    *,
    mahkeme: str,
    dosya_no: str,
    davaci: str,
    davali: str,
    vekil: str,
    konu: str,
    ekstra_ust: str = "",
) -> str:
    court = (mahkeme or "[MAHKEME ADI]").strip()
    if not court.endswith("`NE") and not court.endswith("NE"):
        court = court.rstrip(".") + "`NE"
    lines = [court, ""]
    if ekstra_ust.strip():
        lines.append(ekstra_ust.strip())
        lines.append("")
    if dosya_no.strip():
        lines.append(f"DOSYA NO\t\t: {dosya_no.strip()}")
        lines.append("")
    lines.extend(
        [
            f"DAVACI\t\t: {davaci or '[Ad Soyad / Unvan] (TCKN: )'}",
            "ADRES\t\t: [Adres]",
            "",
            f"VEKİLİ\t\t: {vekil or 'Av. [Ad Soyad]'}",
            "ADRES\t\t: [Vekil adresi]",
            "",
            f"DAVALI\t\t: {davali or '[Ad Soyad / Unvan]'}",
            "ADRES\t\t: [Davalı adresi]",
            "",
            f"KONU\t\t: {konu or '[Kısa konu]'}",
            "",
            "DAVA DEĞERİ\t: [Tutar] TL (Fazlaya ilişkin haklarımız saklıdır.)",
            "",
        ]
    )
    return "\n".join(lines)


def _kapanis(vekil: str) -> str:
    name = vekil.strip() if vekil.strip() and "[" not in vekil else "Av. [Ad Soyad]"
    return (
        "SONUÇ VE İSTEM\t:\n\n"
        "\tYukarıda arz ve izah edilen sebepler doğrultusunda;\n\n"
        "\t[Net ve numaralı talepler]\n\n"
        "\tYargılama giderleri ve vekalet ücretinin karşı tarafa yükletilmesine karar verilmesini "
        "vekaleten saygılarımızla arz ve talep ederiz. [GG/AA/YYYY]\n\n\n"
        "Davacı Vekili\n"
        f"{name}\n"
    )


def _ekler_block(ekler: str) -> str:
    if ekler.strip():
        items = [e.strip() for e in re_split_ekler(ekler) if e.strip()]
        body = "\n".join(f"{i}. {e}" for i, e in enumerate(items, 1))
    else:
        body = "1. [Vekaletname]\n2. [Dayanak belgeler]\n3. [Tebligat / ödeme belgesi — varsa]"
    return f"EKLER\n-----\n{body}\n"


def re_split_ekler(ekler: str) -> list[str]:
    import re

    parts = re.split(r"[\n;|]+", ekler)
    out: list[str] = []
    for p in parts:
        p = p.strip(" -•\t")
        if p:
            out.append(p)
    return out


def _body_for_tur(key: str) -> tuple[str, list[str]]:
    """(markdown gövde, bölüm listesi)."""
    if key == "cevap":
        body = """AÇIKLAMALAR
-----------
1. [Davanın konusu ve dosya özeti — kısa]
2. [Ön itirazlar varsa: görev / yetki / husumet / süre — yoksa 'ön itirazımız yoktur']
3. [Davacının 1. iddiası → kabul / kısmen kabul / red + gerekçe]
4. [Davacının 2. iddiası → …]
5. [Çekişmeli olguların özeti]
6. [Hukuki değerlendirme — doğrulanmış madde atıfları]
7. [İçtihat — doğrulanmış esas/karar; yoksa atlama]

HUKUKİ SEBEPLER
---------------
[HMK ve ilgili maddeler — search_mevzuat ile doğrula]

DELİLLER
--------
1. [Karşı delil — hangi iddiaya]
2. [ ]

SONUÇ VE TALEP
---------------
Yukarıda açıklanan nedenlerle;
1. [Davanın reddi / kısmen reddi]
2. [Yargılama giderleri ve vekalet ücreti]
"""
        return body, [
            "mahkeme",
            "taraflar",
            "konu",
            "aciklamalar",
            "hukuki_sebepler",
            "deliller",
            "sonuc_ve_talep",
            "ekler",
            "imza",
        ]

    if key == "islah":
        body = """AÇIKLAMALAR
-----------
1. [Islahın konusu: hangi kısım değiştiriliyor]
2. [Önceki dilekçeye atıf — tarih / sunuluş]
3. [Eski metin özeti]
4. [Yeni / ıslah edilmiş metin — ayrıntılı]
5. [Islahın hukuki dayanağı ve süresi]
6. [Mevzuat ve içtihat — doğrulanmış]

HUKUKİ SEBEPLER
---------------
[HMK ıslah hükümleri ve ilgili maddeler]

DELİLLER
--------
1. [ ]
2. [ ]

SONUÇ VE TALEP
---------------
Yukarıda açıklanan nedenlerle;
1. [Islahın kabulü]
2. [Islah sonrası asıl talep]
3. [Yargılama giderleri ve vekalet ücreti]
"""
        return body, [
            "mahkeme",
            "taraflar",
            "konu",
            "aciklamalar",
            "hukuki_sebepler",
            "deliller",
            "sonuc_ve_talep",
            "ekler",
            "imza",
        ]

    if key == "istinaf":
        body = """AÇIKLAMALAR
-----------
1. [İlk derece mahkemesi, esas/karar no, karar tarihi, tebliğ tarihi]
2. [Hükmün özeti — neye hükmedildi]
3. [İstinaf sebebi 1 — hukuka aykırılık / maddi hata; ayrıntılı]
4. [İstinaf sebebi 2 — …]
5. [Delillerin ve tanık beyanlarının değerlendirme hatası — varsa]
6. [Mevzuat ve içtihat — doğrulanmış]

HUKUKİ SEBEPLER
---------------
[HMK istinaf ve ilgili maddeler]

DELİLLER
--------
1. [İlk derece dosyası / karar sureti]
2. [ ]

SONUÇ VE TALEP
---------------
Yukarıda açıklanan nedenlerle;
1. [Kararın kaldırılması / bozulması / yeniden esas hakkında inceleme]
2. [Esasa ilişkin talepler]
3. [Yargılama giderleri ve vekalet ücreti]
"""
        return body, [
            "mahkeme",
            "taraflar",
            "konu",
            "aciklamalar",
            "hukuki_sebepler",
            "deliller",
            "sonuc_ve_talep",
            "ekler",
            "imza",
        ]

    if key == "temyiz":
        body = """AÇIKLAMALAR
-----------
1. [Temyiz edilen karar: mahkeme/daire, esas, karar, tarih, tebliğ]
2. [Hüküm fıkrasının özeti]
3. [Temyiz sebebi 1 — hukuki aykırılık; Yargıtay denetimine uygun formül]
4. [Temyiz sebebi 2 — …]
5. [İstinaf aşamasındaki değerlendirme hatası — varsa]
6. [Mevzuat ve içtihat — doğrulanmış]

HUKUKİ SEBEPLER
---------------
[HMK temyiz ve ilgili maddeler]

DELİLLER
--------
1. [Karar sureti / istinaf kararı]
2. [ ]

SONUÇ VE TALEP
---------------
Yukarıda açıklanan nedenlerle;
1. [Bozma / onama / düzelterek onama talebi]
2. [Yargılama giderleri ve vekalet ücreti]
"""
        return body, [
            "mahkeme",
            "taraflar",
            "konu",
            "aciklamalar",
            "hukuki_sebepler",
            "deliller",
            "sonuc_ve_talep",
            "ekler",
            "imza",
        ]

    if key == "icra_itiraz":
        body = """AÇIKLAMALAR
-----------
1. [İcra dairesi, dosya/takip no, alacaklı, borçlu]
2. [Ödeme emri / takip tarihi ve tebliğ tarihi]
3. [İtirazın türü ve süresi (imza / borç / faiz / yetki vb.)]
4. [İtiraz gerekçeleri — olgular ayrıntılı]
5. [Hukuki dayanak — İİK ve ilgili maddeler, doğrulanmış]
6. [İçtihat — doğrulanmış esas/karar]

HUKUKİ SEBEPLER
---------------
[İİK ve ilgili maddeler]

DELİLLER
--------
1. [Ödeme emri / takip belgesi]
2. [ ]

SONUÇ VE TALEP
---------------
Yukarıda açıklanan nedenlerle;
1. [İtirazın kabulü / takibin durdurulması / iptali]
2. [Yargılama / takip giderleri ve vekalet ücreti]
"""
        return body, [
            "mahkeme",
            "taraflar",
            "konu",
            "aciklamalar",
            "hukuki_sebepler",
            "deliller",
            "sonuc_ve_talep",
            "ekler",
            "imza",
        ]

    # dava (varsayılan)
    body = """AÇIKLAMALAR
-----------
1. [Taraflar ve ilişki — kısa tanıtım]
2. [Olaylar tarih sırasıyla; her olay ayrı madde, 2–6 cümle]
3. [Zarar / ihlal / uyuşmazlığın doğumu]
4. [Delil ve belgelere atıf — hangi olguyu ispatlar]
5. [Hukuki nitelendirme]
6. [İlgili mevzuat — search_mevzuat / get_mevzuat_content ile doğrula]
7. [İçtihat — search_karar / get_karar; esas ve karar no; uydurma]

HUKUKİ SEBEPLER
---------------
[TMK / HMK / TBK / ilgili kanun maddeleri — doğrulanmış]

DELİLLER
--------
1. [ ]
2. [ ]
3. [Tanık — varsa ad soyad]

SONUÇ VE TALEP
---------------
Yukarıda açıklanan nedenlerle;
1. [Asıl talep — net ve uygulanabilir]
2. [Fer'i talepler: tedbir / nafaka / tazminat vb. — varsa]
3. [Yargılama giderleri ve vekalet ücreti]
"""
    return body, [
        "mahkeme",
        "taraflar",
        "konu",
        "aciklamalar",
        "hukuki_sebepler",
        "deliller",
        "sonuc_ve_talep",
        "ekler",
        "imza",
    ]


def dilekce_taslagi(
    tur: str,
    *,
    mahkeme: str = "",
    davaci: str = "",
    davali: str = "",
    konu: str = "",
    dosya_no: str = "",
    vekil: str = "",
    ekler: str = "",
    icra_dairesi: str = "",
    takip_no: str = "",
    karar_ozeti: str = "",
    uslup_notlari: str = "",
    atif_mevzuat: list[dict[str, Any]] | str | None = None,
    atif_karar: list[dict[str, Any]] | str | None = None,
) -> dict[str, Any]:
    key = _normalize_tur(tur)
    if not key:
        return {
            "error": f"Geçersiz tür: {tur}. Kullanın: {', '.join(VALID_TURLER)}",
        }
    title = TUR_ETIKET[key]

    ekstra = ""
    if key == "icra_itiraz":
        ekstra = (
            f"İcra Dairesi : {icra_dairesi or '[İcra Dairesi]'}\n"
            f"Takip No     : {takip_no or dosya_no or '[Takip / Dosya No]'}"
        )
    elif key in {"istinaf", "temyiz"} and karar_ozeti.strip():
        ekstra = f"Temyize / istinafa konu karar : {karar_ozeti.strip()}"
    elif key in {"istinaf", "temyiz"}:
        ekstra = "Temyize / istinafa konu karar : [Mahkeme, Esas, Karar, Tarih]"

    header = _header_block(
        mahkeme=mahkeme,
        dosya_no=dosya_no if key != "icra_itiraz" else (dosya_no or takip_no),
        davaci=davaci,
        davali=davali,
        vekil=vekil,
        konu=konu or title.title(),
        ekstra_ust=ekstra,
    )
    if key == "icra_itiraz" and not mahkeme.strip():
        header = header.replace("[MAHKEME ADI]", icra_dairesi or "[İCRA DAİRESİ / MAHKEME]")

    body, bolumler = _body_for_tur(key)
    body = body.replace("AÇIKLAMALAR\n-----------", "AÇIKLAMALAR\t:")
    if "SONUÇ VE TALEP" in body:
        body = body.split("SONUÇ VE TALEP")[0].rstrip() + "\n"
    mev_list = parse_atif_list(atif_mevzuat)
    kar_list = parse_atif_list(atif_karar)
    if mev_list or kar_list:
        body = inject_atiflar(body, mevzuat=mev_list, karar=kar_list)
        if "ictihat" not in bolumler and kar_list:
            # deliller öncesi
            if "deliller" in bolumler:
                i = bolumler.index("deliller")
                bolumler = bolumler[:i] + ["ictihat"] + bolumler[i:]
            else:
                bolumler = list(bolumler) + ["ictihat"]

    markdown = (
        f"{header}"
        f"**{title}**\n\n"
        f"{body}\n"
        f"{_ekler_block(ekler)}\n"
        f"{_kapanis(vekil)}"
    )
    if uslup_notlari.strip():
        markdown += (
            "\nÜSLUP (yerel örneklerinize uyun)\n"
            "----------------\n"
            + uslup_notlari.strip()
            + "\n"
        )

    rehber = list(_ORTAK_REHBER) + list(_TUR_REHBER.get(key, []))
    if mev_list or kar_list:
        rehber = [
            "Şablondaki HUKUKİ SEBEPLER ve İÇTİHAT MCP atıflarıyla dolduruldu; "
            "yalnızca bunları kullan, yeni esas/karar/madde uydurma.",
            *rehber,
        ]
    uyari = (
        f"{title} taslağıdır. Göndermeden önce vekil inceler. "
        "Bu metin hukuki tavsiye değildir. Atıflar MCP araçlarıyla doğrulanmalıdır."
    )
    talimat = (
        "Bu iskeleti doldur: yer tutucuları ([…]) kaldır, her bölümü detaylandır, "
        "yazim_rehberi kurallarına uy, uydurma esas/karar/madde yazma. "
        "Bitince udf_yaz ile kaydetmeyi teklif et."
    )
    if mev_list or kar_list:
        talimat = (
            "Araştırma atıfları şablona yerleştirildi. Olayları ve sonucu yazarken "
            "HUKUKİ SEBEPLER / İÇTİHAT bloklarındaki künye ve özetleri kullan; "
            "listede olmayan atıf ekleme. " + talimat
        )
    return {
        "tur": key,
        "baslik": title,
        "markdown": markdown.strip() + "\n",
        "uyari": uyari,
        "uslup_uygulandi": bool(uslup_notlari.strip()),
        "bolumler": bolumler,
        "yazim_rehberi": rehber,
        "talimat": talimat,
        "atif_mevzuat_adet": len(mev_list),
        "atif_karar_adet": len(kar_list),
        "atiflar_yerlestirildi": bool(mev_list or kar_list),
    }
