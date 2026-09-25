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
        joined = line.strip()
        i += 1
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


def _xml_bool(value: bool) -> str:
    return "true" if value else "false"


def build_content_xml(blocks: list[Block]) -> str:
    """UYAP Doküman Editörü 1.8: CDATA ofsetleri, hvl-default, tablo yok.

    Editör tanımadığı tablo çerçevesi veya stil çözümleyici ile dosyayı açmıyor.
    Tablolar ' | ' ile paragrafa çevrilir.
    """
    elements: list[str] = []
    pieces: list[str] = []
    offset = 0

    def emit_piece(text: str, *, tag: str, bold: bool, italic: bool, underline: bool, size: int) -> str:
        nonlocal offset
        if text == "":
            return ""
        start = offset
        pieces.append(text)
        offset += len(text)
        extra = ' underline="true"' if underline else ""
        return (
            f'    <{tag} resolver="hvl-default" family="Times New Roman" size="{size}" '
            f'bold="{_xml_bool(bold)}" italic="{_xml_bool(italic)}"{extra} '
            f'startOffset="{start}" length="{len(text)}"/>'
        )

    def emit_paragraph(runs: list[Run], alignment: int, size: int) -> None:
        raw = "".join(r.text for r in runs)
        align = alignment
        if raw.strip().endswith("`NE") or raw.strip().endswith("NE"):
            if "MAHKEME" in raw.upper() or raw.strip().endswith("`NE"):
                align = 1
        if raw.strip() in {"Davacı Vekili", "DAVACI VEKİLİ"} or raw.strip().startswith("Av. "):
            align = 2
        chunks: list[str] = []
        label = ""
        rest = raw
        if "\t" in raw and ":" in raw:
            label, rest = raw.split(":", 1)
            label = label + ":"
        if label:
            for part in label.split("\t"):
                if part:
                    chunks.append(emit_piece(part, tag="content", bold=True, italic=False, underline=True, size=size))
                else:
                    chunks.append(emit_piece("\t", tag="tab", bold=True, italic=False, underline=True, size=size))
            if "\t" not in label:
                pass
            else:
                # split ate the tabs; re-emit tabs between label pieces
                chunks = []
                bits = label.split("\t")
                for i, bit in enumerate(bits):
                    if i:
                        chunks.append(emit_piece("\t", tag="tab", bold=True, italic=False, underline=True, size=size))
                    if bit:
                        chunks.append(emit_piece(bit, tag="content", bold=True, italic=False, underline=True, size=size))
            if rest:
                chunks.append(emit_piece(rest, tag="content", bold=False, italic=False, underline=False, size=size))
        else:
            usable = [r for r in runs if r.text] or [Run(raw or " ")]
            for run in usable:
                bold = run.bold or align in {1, 2}
                chunks.append(emit_piece(run.text, tag="content", bold=bold, italic=run.italic, underline=False, size=size))
        chunks.append(emit_piece("\n", tag="content", bold=False, italic=False, underline=False, size=size))
        elements.append(
            f'  <paragraph Alignment="{align}" resolver="hvl-default">\n'
            + "\n".join(c for c in chunks if c)
            + "\n  </paragraph>"
        )

    for block in blocks:
        if isinstance(block, Paragraph):
            emit_paragraph(block.runs, block.alignment, block.font_size)
            continue
        for row in block.rows:
            cells = []
            for cell in row:
                cells.append("".join(r.text for r in cell).strip())
            line = " | ".join(c for c in cells if c)
            emit_paragraph([Run(line or " ")], 0, 12)

    body = "".join(pieces).replace("]]>", "]]]]><![CDATA[>")
    return (
        '<?xml version="1.0" encoding="UTF-8" ?>\n'
        '<template format_id="1.8">\n'
        f"<content><![CDATA[{body}]]></content>\n"
        "<properties>"
        '<pageFormat mediaSizeName="1" leftMargin="70.875" rightMargin="70.875" '
        'topMargin="70.875" bottomMargin="70.875" paperOrientation="1" '
        'headerFOffset="20.0" footerFOffset="20.0"/>'
        "</properties>\n"
        "<styles>"
        '<style name="default" description="Geçerli" italic="false" bold="false" '
        'FONT_ATTRIBUTE_KEY="javax.swing.plaf.FontUIResource[family=Times New Roman,name=Times New Roman,style=plain,size=12]" '
        'size="12" family="Times New Roman"/>'
        '<style name="hvl-default" description="Gövde" size="12" family="Times New Roman"/>'
        "</styles>\n"
        '<elements resolver="hvl-default">\n'
        + "\n".join(elements)
        + "\n</elements>\n"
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
