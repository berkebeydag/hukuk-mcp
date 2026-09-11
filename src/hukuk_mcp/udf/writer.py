"""UYAP UDF yazma: ZIP + content.xml (kalın/italik/tablo/girinti)."""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

_MD_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_MD_UL = re.compile(r"^[-*+]\s+(.*)$")
_MD_OL = re.compile(r"^(\d+)[.)]\s+(.*)$")
_INLINE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)")


@dataclass
class Run:
    text: str
    bold: bool = False
    italic: bool = False


@dataclass
class Paragraph:
    runs: list[Run] = field(default_factory=list)
    alignment: int = 0  # 0 left, 1 center, 2 right
    indent: float = 0.0
    font_size: int = 12


@dataclass
class Table:
    rows: list[list[list[Run]]] = field(default_factory=list)


Block = Paragraph | Table


def parse_inline(text: str) -> list[Run]:
    runs: list[Run] = []
    pos = 0
    for match in _INLINE.finditer(text):
        if match.start() > pos:
            runs.append(Run(text[pos : match.start()]))
        token = match.group(0)
        if token.startswith("**") and token.endswith("**"):
            runs.append(Run(token[2:-2], bold=True))
        elif token.startswith("*") and token.endswith("*"):
            runs.append(Run(token[1:-1], italic=True))
        else:
            runs.append(Run(token.strip("`")))
        pos = match.end()
    if pos < len(text):
        runs.append(Run(text[pos:]))
    return [r for r in runs if r.text] or [Run("")]


def _is_title(text: str) -> bool:
    stripped = text.strip()
    if stripped in {"T.C.", "T.C"}:
        return True
    letters = [c for c in stripped if c.isalpha()]
    if len(stripped) >= 8 and letters and all(c.isupper() or not c.isalpha() for c in stripped):
        if any(word in stripped for word in ("DİLEKÇE", "MAHKEME", "TALEP", "CEVAP", "İSTİNAF", "TEMYİZ")):
            return True
    return False


def markdown_to_blocks(markdown: str) -> list[Block]:
    text = (markdown or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    blocks: list[Block] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if line.strip().startswith("|"):
            table_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                table_lines.append(lines[i])
                i += 1
            table = _md_table(table_lines)
            if table:
                blocks.append(table)
            continue
        heading = _MD_HEADING.match(line.strip())
        if heading:
            level = len(heading.group(1))
            runs = parse_inline(heading.group(2).strip())
            for run in runs:
                run.bold = True
            blocks.append(Paragraph(runs, alignment=1 if level <= 2 else 0, font_size=14 if level <= 2 else 12))
            i += 1
            continue
        ul = _MD_UL.match(line.strip())
        if ul:
            runs = [Run("• ")] + parse_inline(ul.group(1))
            blocks.append(Paragraph(runs, indent=20.0))
            i += 1
            continue
        ol = _MD_OL.match(line.strip())
        if ol:
            runs = [Run(f"{ol.group(1)}. ")] + parse_inline(ol.group(2))
            blocks.append(Paragraph(runs, indent=20.0))
            i += 1
            continue
        if line.startswith("    ") or line.startswith("\t"):
            blocks.append(Paragraph(parse_inline(line.strip()), indent=28.0))
            i += 1
            continue
        chunk = [line]
        i += 1
        while i < len(lines) and lines[i].strip() and not lines[i].strip().startswith("|") and not _MD_HEADING.match(lines[i].strip()):
            if _MD_UL.match(lines[i].strip()) or _MD_OL.match(lines[i].strip()):
                break
            chunk.append(lines[i])
            i += 1
        joined = " ".join(part.strip() for part in chunk)
        para = Paragraph(parse_inline(joined))
        if _is_title(joined):
            para.alignment = 1
            for run in para.runs:
                run.bold = True
        blocks.append(para)
    return blocks or [Paragraph([Run("")])]


def _md_table(lines: list[str]) -> Table | None:
    rows: list[list[list[Run]]] = []
    for line in lines:
        raw = line.strip().strip("|")
        cells = [c.strip() for c in raw.split("|")]
        if cells and all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
            continue
        rows.append([parse_inline(c) for c in cells])
    return Table(rows) if rows else None


def _flat_text(blocks: list[Block]) -> str:
    parts: list[str] = []
    for block in blocks:
        if isinstance(block, Paragraph):
            parts.append("".join(r.text for r in block.runs))
        else:
            for row in block.rows:
                parts.append("\t".join("".join(r.text for r in cell) for cell in row))
    return "\n".join(parts)


def _font_style(bold: bool, italic: bool) -> int:
    return (1 if bold else 0) + (2 if italic else 0)


def build_content_xml(blocks: list[Block]) -> str:
    elements: list[str] = []
    styles: dict[str, str] = {}
    pieces: list[str] = []
    offset = 0

    def style_name(bold: bool, italic: bool, size: int) -> str:
        key = f"c{_font_style(bold, italic)}_{size}"
        if key not in styles:
            styles[key] = (
                f'  <style name="{key}" type="character" description="run">\n'
                f'    <resolver type="font">\n'
                f'      <font name="Times New Roman" size="{size}" style="{_font_style(bold, italic)}"/>\n'
                "    </resolver>\n"
                "  </style>"
            )
        return key

    def emit_runs(runs: list[Run], size: int) -> str:
        nonlocal offset
        chunks = []
        for run in runs:
            length = len(run.text)
            pieces.append(run.text)
            name = style_name(run.bold, run.italic, size)
            chunks.append(
                f'      <character style="{name}">\n'
                f'        <content startOffset="{offset}" length="{length}"/>\n'
                "      </character>"
            )
            offset += length
        return "\n".join(chunks) if chunks else (
            f'      <content startOffset="{offset}" length="0"/>'
        )

    def add_sep() -> None:
        nonlocal offset
        pieces.append("\n")
        offset += 1

    for idx, block in enumerate(blocks):
        if isinstance(block, Paragraph):
            indent_attr = f' LeftIndent="{block.indent:.2f}"' if block.indent else ""
            inner = emit_runs(block.runs, block.font_size)
            elements.append(
                f'  <paragraph Alignment="{block.alignment}"{indent_attr}>\n'
                f"{inner}\n"
                "  </paragraph>"
            )
        else:
            row_xml = []
            for r_i, row in enumerate(block.rows):
                cells = []
                for c_i, cell in enumerate(row):
                    inner = emit_runs(cell, 12)
                    cells.append(
                        "      <cell>\n"
                        '        <paragraph Alignment="0">\n'
                        f"{inner}\n"
                        "        </paragraph>\n"
                        "      </cell>"
                    )
                    if c_i < len(row) - 1:
                        pieces.append("\t")
                        offset += 1
                row_xml.append("    <row>\n" + "\n".join(cells) + "\n    </row>")
                if r_i < len(block.rows) - 1:
                    add_sep()
            elements.append("  <table>\n" + "\n".join(row_xml) + "\n  </table>")
        if idx < len(blocks) - 1:
            add_sep()

    body = "".join(pieces)
    safe_body = body.replace("]]>", "]]]]><![CDATA[>")

    style_xml = "\n".join(
        [
            '  <style name="default" type="paragraph" description="Geçerli">\n'
            '    <resolver type="font">\n'
            '      <font name="Times New Roman" size="12" style="0"/>\n'
            "    </resolver>\n"
            "  </style>",
            *styles.values(),
        ]
    )
    elements_xml = "\n".join(elements)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<template format_id="1.8" view_pref="page" application="hukuk-mcp">\n'
        "<properties>\n"
        '  <pageFormat mediaSizeName="1" leftMargin="70.87" rightMargin="70.87" '
        'topMargin="70.87" bottomMargin="70.87" paperOrientation="1" '
        'headerFOffset="20.0" footerFOffset="20.0"/>\n'
        "</properties>\n"
        "<content><![CDATA["
        f"{safe_body}"
        "]]></content>\n"
        "<elements>\n"
        f"{elements_xml}\n"
        "</elements>\n"
        "<styles>\n"
        f"{style_xml}\n"
        "</styles>\n"
        "</template>\n"
    )


def write_udf(path: Path, blocks: list[Block]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    xml = build_content_xml(blocks)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("content.xml", xml.encode("utf-8"))
    return path


def markdown_to_paragraphs(markdown: str) -> list[str]:
    return _flat_text(markdown_to_blocks(markdown)).split("\n")


def markdown_to_udf(markdown: str, output_path: str | Path) -> Path:
    return write_udf(Path(output_path), markdown_to_blocks(markdown))


def _docx_alignment(paragraph) -> int:
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    align = paragraph.alignment
    if align == WD_ALIGN_PARAGRAPH.CENTER:
        return 1
    if align == WD_ALIGN_PARAGRAPH.RIGHT:
        return 2
    return 0


def _docx_indent(paragraph) -> float:
    fmt = paragraph.paragraph_format
    indent = fmt.left_indent or fmt.first_line_indent
    if indent is None:
        return 0.0
    try:
        return float(indent.pt)
    except Exception:
        return 0.0


def _runs_from_paragraph(paragraph) -> list[Run]:
    runs = [
        Run(r.text, bold=bool(r.bold), italic=bool(r.italic))
        for r in paragraph.runs
        if r.text
    ]
    if not runs and paragraph.text:
        runs = [Run(paragraph.text)]
    return runs or [Run("")]


def docx_to_blocks(docx_path: Path) -> list[Block]:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table as DocxTable
    from docx.text.paragraph import Paragraph as DocxParagraph

    doc = Document(str(docx_path))
    blocks: list[Block] = []
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = DocxParagraph(child, doc)
            if not paragraph.text.strip():
                continue
            para = Paragraph(
                _runs_from_paragraph(paragraph),
                alignment=_docx_alignment(paragraph),
                indent=_docx_indent(paragraph),
            )
            if _is_title(paragraph.text):
                para.alignment = para.alignment or 1
                for run in para.runs:
                    run.bold = True
            blocks.append(para)
        elif child.tag == qn("w:tbl"):
            table = DocxTable(child, doc)
            rows: list[list[list[Run]]] = []
            for row in table.rows:
                cells = []
                for cell in row.cells:
                    cell_runs: list[Run] = []
                    for p in cell.paragraphs:
                        cell_runs.extend(_runs_from_paragraph(p))
                    cells.append(cell_runs or [Run("")])
                rows.append(cells)
            if rows:
                blocks.append(Table(rows))
    return blocks or [Paragraph([Run("")])]


def docx_to_paragraphs(docx_path: Path) -> list[str]:
    return _flat_text(docx_to_blocks(Path(docx_path))).split("\n")


def docx_to_udf(docx_path: str | Path, output_path: str | Path) -> Path:
    return write_udf(Path(output_path), docx_to_blocks(Path(docx_path)))


def default_output_dir() -> Path:
    return Path.cwd() / "cikti"


def resolve_output(filename: str, output_dir: str = "") -> Path:
    name = filename.strip() or "belge.udf"
    if not name.lower().endswith(".udf"):
        name += ".udf"
    directory = Path(output_dir) if output_dir else default_output_dir()
    target = Path(name)
    if target.is_absolute():
        return target
    return directory / name
