"""UYAP UDF okuma."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET


def read_udf_text(path: str | Path) -> str:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"UDF bulunamadı: {path}")
    with zipfile.ZipFile(path, "r") as zf:
        names = zf.namelist()
        xml_name = next((n for n in names if n.lower().endswith("content.xml")), None)
        if not xml_name:
            raise ValueError(f"content.xml yok. Arşiv: {names}")
        raw = zf.read(xml_name)
    xml = raw.decode("utf-8", errors="replace")
    cdata = re.search(r"<!\[CDATA\[(.*?)\]\]>", xml, re.DOTALL)
    if cdata:
        return cdata.group(1).strip()
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return _strip_tags(xml)
    content = None
    for el in root.iter():
        tag = el.tag.split("}")[-1].lower()
        if tag == "content" and (el.text or "").strip():
            content = el
            break
    if content is not None and (content.text or "").strip():
        return content.text.strip()
    return _strip_tags(xml)


def _strip_tags(xml: str) -> str:
    text = re.sub(r"<[^>]+>", " ", xml)
    return re.sub(r"\s+", " ", text).strip()
