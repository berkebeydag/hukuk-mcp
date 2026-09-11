"""Yargıtay / Danıştay daire kısaltmaları."""

from __future__ import annotations

BIRIM_ADI = {
    "ALL": "",
    "H1": "1. Hukuk Dairesi",
    "H2": "2. Hukuk Dairesi",
    "H3": "3. Hukuk Dairesi",
    "H4": "4. Hukuk Dairesi",
    "H5": "5. Hukuk Dairesi",
    "H6": "6. Hukuk Dairesi",
    "H7": "7. Hukuk Dairesi",
    "H8": "8. Hukuk Dairesi",
    "H9": "9. Hukuk Dairesi",
    "H10": "10. Hukuk Dairesi",
    "H11": "11. Hukuk Dairesi",
    "H12": "12. Hukuk Dairesi",
    "H13": "13. Hukuk Dairesi",
    "H14": "14. Hukuk Dairesi",
    "H15": "15. Hukuk Dairesi",
    "H16": "16. Hukuk Dairesi",
    "H17": "17. Hukuk Dairesi",
    "H18": "18. Hukuk Dairesi",
    "H19": "19. Hukuk Dairesi",
    "H20": "20. Hukuk Dairesi",
    "H21": "21. Hukuk Dairesi",
    "H22": "22. Hukuk Dairesi",
    "H23": "23. Hukuk Dairesi",
    "C1": "1. Ceza Dairesi",
    "C2": "2. Ceza Dairesi",
    "C3": "3. Ceza Dairesi",
    "C4": "4. Ceza Dairesi",
    "C5": "5. Ceza Dairesi",
    "C6": "6. Ceza Dairesi",
    "C7": "7. Ceza Dairesi",
    "C8": "8. Ceza Dairesi",
    "C9": "9. Ceza Dairesi",
    "C10": "10. Ceza Dairesi",
    "C11": "11. Ceza Dairesi",
    "C12": "12. Ceza Dairesi",
    "C13": "13. Ceza Dairesi",
    "C14": "14. Ceza Dairesi",
    "C15": "15. Ceza Dairesi",
    "C16": "16. Ceza Dairesi",
    "C17": "17. Ceza Dairesi",
    "C18": "18. Ceza Dairesi",
    "C19": "19. Ceza Dairesi",
    "C20": "20. Ceza Dairesi",
    "C21": "21. Ceza Dairesi",
    "C22": "22. Ceza Dairesi",
    "C23": "23. Ceza Dairesi",
    "HGK": "Hukuk Genel Kurulu",
    "CGK": "Ceza Genel Kurulu",
    "BGK": "Büyük Genel Kurulu",
    "HBK": "Hukuk Daireleri Başkanlar Kurulu",
    "CBK": "Ceza Daireleri Başkanlar Kurulu",
    "D1": "1. Daire",
    "D2": "2. Daire",
    "D3": "3. Daire",
    "D4": "4. Daire",
    "D5": "5. Daire",
    "D6": "6. Daire",
    "D7": "7. Daire",
    "D8": "8. Daire",
    "D9": "9. Daire",
    "D10": "10. Daire",
    "D11": "11. Daire",
    "D12": "12. Daire",
    "D13": "13. Daire",
    "D14": "14. Daire",
    "D15": "15. Daire",
    "D16": "16. Daire",
    "D17": "17. Daire",
    "DBGK": "Büyük Gen.Kur.",
    "IDDK": "İdare Dava Daireleri Kurulu",
    "VDDK": "Vergi Dava Daireleri Kurulu",
    "IBK": "İçtihatları Birleştirme Kurulu",
    "IIK": "İdari İşler Kurulu",
    "DBK": "Başkanlar Kurulu",
    "AYIM": "Askeri Yüksek İdare Mahkemesi",
    "AYIM1": "Askeri Yüksek İdare Mahkemesi 1. Daire",
    "AYIM2": "Askeri Yüksek İdare Mahkemesi 2. Daire",
    "AYIM3": "Askeri Yüksek İdare Mahkemesi 3. Daire",
}

COURT_TYPES = (
    "YARGITAYKARARI",
    "DANISTAYKARAR",
    "YERELHUKUK",
    "ISTINAFHUKUK",
    "KYB",
)

MEVZUAT_TURLERI = (
    "KANUN",
    "CB_KARARNAME",
    "YONETMELIK",
    "CB_YONETMELIK",
    "CB_KARAR",
    "CB_GENELGE",
    "KHK",
    "TUZUK",
    "KKY",
    "UY",
    "TEBLIGLER",
    "MULGA",
)


def resolve_birim(value: str) -> str:
    key = (value or "").strip()
    if not key or key.upper() == "ALL":
        return ""
    return BIRIM_ADI.get(key.upper(), key)


def to_iso_start(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if value.endswith("Z") or "T" in value:
        return value
    return f"{value}T00:00:00.000Z"


def to_iso_end(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if value.endswith("Z") or "T" in value:
        return value
    return f"{value}T23:59:59.999Z"


def split_esas_karar(value: str) -> tuple[str, str]:
    """'2024/1184' veya 'E. 2024/1184' → (yıl, sıra)."""
    raw = (value or "").strip()
    if not raw:
        return "", ""
    raw = raw.replace("E.", " ").replace("K.", " ").replace("e.", " ").replace("k.", " ")
    raw = raw.replace(" ", "")
    if "/" in raw:
        year, sira = raw.split("/", 1)
        return year.strip(), sira.strip()
    if raw.isdigit() and len(raw) == 4:
        return raw, ""
    return "", raw
