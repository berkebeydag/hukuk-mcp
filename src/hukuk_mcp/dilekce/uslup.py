"""Yerel dilekçe örneklerinden üslup notları."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from hukuk_mcp.udf.reader import read_udf_text

INDEX_NAME = "uslup.json"


def default_dir() -> Path:
    return Path.cwd() / "uslup"


def _index_path(folder: Path) -> Path:
    return folder / INDEX_NAME


def _load_index(folder: Path) -> list[dict[str, Any]]:
    path = _index_path(folder)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    return data if isinstance(data, list) else []


def _save_index(folder: Path, items: list[dict[str, Any]]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    _index_path(folder).write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def list_samples(folder: str = "") -> dict[str, Any]:
    directory = Path(folder) if folder else default_dir()
    items = _load_index(directory)
    return {"klasor": str(directory.resolve()), "ornekler": items, "adet": len(items)}


def extract_notes(text: str) -> dict[str, Any]:
    lines = [ln.rstrip() for ln in (text or "").replace("\r\n", "\n").split("\n")]
    nonempty = [ln.strip() for ln in lines if ln.strip()]
    header = "\n".join(nonempty[:12])
    footer = "\n".join(nonempty[-10:]) if len(nonempty) > 12 else ""
    has_tc = any(ln.replace(".", "").strip() == "T.C." or ln.strip().startswith("T.C.") for ln in nonempty[:8])
    mahkeme = next((ln for ln in nonempty[:15] if "MAHKEME" in ln.upper() or "HÂKİMLİĞİ" in ln.upper()), "")
    sonuc = next((ln for ln in nonempty if "SONUÇ" in ln.upper() or "TALEP" in ln.upper()), "")
    vekil = next((ln for ln in nonempty if "VEKİL" in ln.upper() or ln.startswith("Av.")), "")
    avg_len = round(sum(len(ln) for ln in nonempty) / max(len(nonempty), 1), 1)
    hitap = []
    for ln in nonempty:
        if re.search(r"sunar[ıi]m|arz\s+ederim|sayg[ıi]lar[ıi]mla", ln, re.I):
            hitap.append(ln)
    sections = []
    for ln in nonempty:
        up = ln.upper()
        for label in (
            "AÇIKLAMALAR",
            "ACIKLAMALAR",
            "HUKUKİ SEBEPLER",
            "HUKUKI SEBEPLER",
            "DELİLLER",
            "DELILLER",
            "SONUÇ",
            "SONUC",
            "EKLER",
            "KONU",
        ):
            if up.startswith(label) or label in up[:40]:
                sections.append(ln)
                break
    numbered = sum(1 for ln in nonempty if re.match(r"^\d+[\).\-:]", ln))
    notes = (
        "Üslup notları (yerel örneklerden):\n"
        f"- Başlık T.C. ile başlıyor: {'evet' if has_tc else 'hayır'}\n"
        f"- Mahkeme satırı: {mahkeme or 'örnekte net değil'}\n"
        f"- Bölüm başlıkları: {'; '.join(list(dict.fromkeys(sections))[:6]) or 'klasik dilekçe bölümleri'}\n"
        f"- Numaralı madde yoğunluğu: {numbered} satır\n"
        f"- Sonuç/talep formülü: {sonuc or 'SONUÇ VE TALEP'}\n"
        f"- Vekil satırı: {vekil or 'örnekte net değil'}\n"
        f"- Kapanış: {'; '.join(hitap[:3]) or 'Saygılarımla arz ederim.'}\n"
        f"- Ortalama satır uzunluğu: {avg_len} karakter\n"
        "- Yeni dilekçede aynı hitap, bölüm sırası ve kapanışı koru; olguları uydurma; "
        "açıklamaları örnekteki gibi numaralı ve ayrıntılı yaz."
    )
    return {
        "has_tc": has_tc,
        "mahkeme": mahkeme,
        "sonuc": sonuc,
        "vekil": vekil,
        "kapanis": hitap[:3],
        "bolumler": list(dict.fromkeys(sections))[:8],
        "numarali_madde": numbered,
        "ortalama_satir": avg_len,
        "baslik_ornek": header,
        "kapanis_ornek": footer,
        "notlar": notes,
    }


def _read_source(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".udf":
        return read_udf_text(path)
    if suffix in {".md", ".txt"}:
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".docx":
        from docx import Document

        doc = Document(str(path))
        return "\n".join(p.text for p in doc.paragraphs)
    raise ValueError(f"Desteklenmeyen tür: {suffix}. udf, docx, md, txt kullanın.")


def save_sample(path: str, *, label: str = "", folder: str = "") -> dict[str, Any]:
    src = Path(path)
    if not src.exists():
        return {"error": f"Dosya yok: {path}"}
    try:
        text = _read_source(src)
    except Exception as exc:
        return {"error": str(exc)}
    directory = Path(folder) if folder else default_dir()
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / src.name
    if src.resolve() != dest.resolve():
        dest.write_bytes(src.read_bytes())
    notes = extract_notes(text)
    items = _load_index(directory)
    record = {
        "etiket": label or src.stem,
        "kaynak": str(src.resolve()),
        "kopya": str(dest.resolve()),
        "karakter": len(text),
        "notlar": notes["notlar"],
    }
    items = [it for it in items if it.get("kopya") != record["kopya"]]
    items.append(record)
    _save_index(directory, items)
    return {"kaydedildi": True, **record, "ozet": notes}


def combined_notes(folder: str = "") -> str:
    directory = Path(folder) if folder else default_dir()
    items = _load_index(directory)
    if not items:
        return ""
    chunks = [it.get("notlar") or "" for it in items[-3:]]
    samples = []
    for it in items[-2:]:
        copy = Path(it.get("kopya") or "")
        if copy.exists():
            try:
                body = _read_source(copy)
            except Exception:
                continue
            samples.append(body[:1500])
    parts = ["\n\n".join(c for c in chunks if c)]
    if samples:
        parts.append("Örnek kesitler:\n" + "\n---\n".join(samples))
    return "\n\n".join(p for p in parts if p)
