"""Turkish case-folding, FTS5 query normalization, and verified official URLs."""

from __future__ import annotations

import base64
import re
from typing import Any

_TR_FOLD_TRANS = str.maketrans(
    {
        "\u0130": "i",  # İ
        "I": "\u0131",  # I -> ı
        "\u00c7": "\u00e7",  # Ç -> ç
        "\u011e": "\u011f",  # Ğ -> ğ
        "\u00d6": "\u00f6",  # Ö -> ö
        "\u015e": "\u015f",  # Ş -> ş
        "\u00dc": "\u00fc",  # Ü -> ü
        "\u00c2": "a",  # Â -> a
        "\u00e2": "a",  # â -> a
        "\u00ce": "i",  # Î -> i
        "\u00ee": "i",  # î -> i
        "\u00db": "u",  # Û -> u
        "\u00fb": "u",  # û -> u
        "\u2019": "'",  # ’
        "\u2018": "'",  # ‘
    }
)

_QUERY_PART_RE = re.compile(
    r'"[^"]*"'
    r"|\(|\)"
    r"|\b(?:AND|OR|NOT)\b"
    r"|\bNEAR(?:/\d+)?\b"
    r"|[^\s()]+"
)
_FTS_OPERATORS = frozenset({"AND", "OR", "NOT"})

_AYM_NORM_HOST = "https://normkararlarbilgibankasi.anayasa.gov.tr"
_AYM_BB_HOST = "https://kararlarbilgibankasi.anayasa.gov.tr"


def tr_fold(text: str) -> str:
    """Deterministic Turkish lowercase folding preserving ı/i distinction."""
    if not text:
        return ""
    cleaned = text.replace("I\u0307", "i").replace("i\u0307", "i")
    return cleaned.translate(_TR_FOLD_TRANS).lower()


def _fold_word_token(token: str) -> str:
    if ":" in token:
        prefix, rest = token.split(":", 1)
        if prefix in ("court", "body"):
            return f"{prefix}:{_fold_word_token(rest)}"
    if token.endswith("*") and len(token) > 1:
        return tr_fold(token[:-1]) + "*"
    return tr_fold(token)


def fold_fts_query(query: str) -> str:
    """Fold Turkish terms in an FTS5 query while preserving operators and quotes."""
    raw = (query or "").strip()
    if not raw:
        return ""
    parts: list[str] = []
    for match in _QUERY_PART_RE.finditer(raw):
        tok = match.group(0)
        if tok in ("(", ")", "court:", "body:"):
            parts.append(tok)
        elif tok.startswith('"') and tok.endswith('"') and len(tok) >= 2:
            inner = tr_fold(tok[1:-1])
            parts.append(f'"{inner}"')
        elif tok in _FTS_OPERATORS or tok == "NEAR" or tok.startswith("NEAR/"):
            parts.append(tok)
        else:
            parts.append(_fold_word_token(tok))
    return " ".join(parts)


def _aym_kbb_token(document_id: str) -> str:
    raw = f"kbb:{document_id}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def official_urls(source: str, document_id: str) -> dict[str, Any]:
    """Derive verified official viewer/API URLs from archive (source, document_id)."""
    src = (source or "").strip().lower()
    doc_id = (document_id or "").strip()
    if not doc_id:
        return {"primary": "", "portal_api": "", "verified_scheme": "none"}

    if src == "aym_norm":
        token = _aym_kbb_token(doc_id)
        url = f"{_AYM_NORM_HOST}/kbb/pages/search/NormDenetimi?id={token}&type=NormDenetimi"
        return {
            "primary": url,
            "portal_api": f"{_AYM_NORM_HOST}/api/core/public/search",
            "verified_scheme": "aym_kbb_norm",
        }

    if src == "aym_bb":
        token = _aym_kbb_token(doc_id)
        url = f"{_AYM_BB_HOST}/kbb/pages/search/BireyselBasvuru?id={token}&type=BireyselBasvuru"
        return {
            "primary": url,
            "portal_api": f"{_AYM_BB_HOST}/api/core/public/search",
            "verified_scheme": "aym_kbb_bireysel",
        }

    if src == "yargitay":
        return {
            "primary": f"https://mevzuat.adalet.gov.tr/ictihat/{doc_id}",
            "portal_api": f"https://karararama.yargitay.gov.tr/getDokuman?id={doc_id}",
            "verified_scheme": "bedesten_ictihat_viewer",
        }

    if src == "danistay":
        return {
            "primary": f"https://mevzuat.adalet.gov.tr/ictihat/{doc_id}",
            "portal_api": f"https://karararama.danistay.gov.tr/getDokuman?id={doc_id}&arananKelime=",
            "verified_scheme": "bedesten_ictihat_viewer",
        }

    if src == "emsal":
        return {
            "primary": f"https://mevzuat.adalet.gov.tr/ictihat/{doc_id}",
            "portal_api": f"https://emsal.uyap.gov.tr/getDokuman?id={doc_id}",
            "verified_scheme": "bedesten_ictihat_viewer",
        }

    return {"primary": "", "portal_api": "", "verified_scheme": "unknown"}
