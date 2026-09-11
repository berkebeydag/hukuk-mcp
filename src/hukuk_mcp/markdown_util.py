"""HTML/PDF → Markdown ve sayfalama."""

from __future__ import annotations

import html as html_lib
import io
import re
from typing import Any

from bs4 import BeautifulSoup

PAGE_SIZE = 5000


def decode_bytes(data: bytes) -> str:
    for encoding in ("utf-8", "windows-1254", "iso-8859-9", "cp1254"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def html_to_markdown(html: str) -> str:
    if not html:
        return ""
    text = html_lib.unescape(html)
    soup = BeautifulSoup(text, "lxml")
    for tag in soup(["script", "style"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for tag in soup.find_all(["p", "div", "tr", "li", "h1", "h2", "h3", "h4", "blockquote"]):
        tag.append("\n")
    raw = soup.get_text("\n")
    raw = raw.replace("\xa0", " ")
    raw = re.sub(r"[ \t]+\n", "\n", raw)
    raw = re.sub(r"\n{3,}", "\n\n", raw)
    return raw.strip()


def pdf_to_markdown(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = []
    for page in reader.pages:
        pages.append(page.extract_text() or "")
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(pages)).strip()


def bytes_to_markdown(data: bytes, mime_type: str | None = None) -> str:
    mime = (mime_type or "").lower()
    if "pdf" in mime:
        return pdf_to_markdown(data)
    text = decode_bytes(data)
    if "html" in mime or "<html" in text[:500].lower() or "<p" in text[:200].lower():
        return html_to_markdown(text)
    return text.strip()


def paginate(text: str, page: int = 1, size: int = PAGE_SIZE) -> dict[str, Any]:
    text = text or ""
    size = max(500, size)
    total_pages = max(1, (len(text) + size - 1) // size)
    page = max(1, min(page, total_pages))
    start = (page - 1) * size
    return {
        "page": page,
        "total_pages": total_pages,
        "total_chars": len(text),
        "content": text[start : start + size],
        "has_more": page < total_pages,
    }


MADDE_SPLIT = re.compile(
    r"(?=(?:^|\n)\s*(?:MADDE|Madde|madde)\s+\d+[./:\-\s])",
    re.MULTILINE,
)


def split_maddeler(text: str) -> list[dict[str, str]]:
    parts = [p.strip() for p in MADDE_SPLIT.split(text) if p.strip()]
    articles: list[dict[str, str]] = []
    header_re = re.compile(r"^\s*(?:MADDE|Madde|madde)\s+(\d+)", re.I)
    for part in parts:
        match = header_re.match(part)
        number = match.group(1) if match else ""
        if not number and not articles:
            articles.append({"madde_no": "", "baslik": "Başlangıç", "text": part})
            continue
        articles.append({"madde_no": number, "baslik": f"MADDE {number}" if number else "", "text": part})
    return articles


def match_boolean(text: str, query: str, case_sensitive: bool = False) -> bool:
    """Basit AND / OR / NOT ve tırnaklı tam cümle eşlemesi."""
    flags = 0 if case_sensitive else re.IGNORECASE
    haystack = text if case_sensitive else text.lower()

    def _has(term: str) -> bool:
        term = term.strip()
        if not term:
            return True
        if term.startswith('"') and term.endswith('"') and len(term) >= 2:
            needle = term[1:-1]
            return needle in haystack if case_sensitive else needle.lower() in haystack
        return re.search(re.escape(term), text, flags) is not None

    tokens = [t.strip() for t in re.split(r"\s+(AND|OR|NOT)\s+", query.strip()) if t.strip()]
    if not tokens:
        return False
    if len(tokens) == 1:
        return _has(tokens[0])

    result = _has(tokens[0])
    i = 1
    while i < len(tokens):
        op = tokens[i].upper()
        if i + 1 >= len(tokens):
            break
        rhs = _has(tokens[i + 1])
        if op == "AND":
            result = result and rhs
        elif op == "OR":
            result = result or rhs
        elif op == "NOT":
            result = result and not rhs
        i += 2
    return result
