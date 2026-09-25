from pathlib import Path

from docx import Document

from hukuk_mcp.cache import get as cache_get, put as cache_put
from hukuk_mcp.clients.karararama import split_resmi_id
from hukuk_mcp.clients.kurumlar import KURUMLAR
from hukuk_mcp.constants import split_esas_karar
from hukuk_mcp.dilekce.sablonlar import dilekce_taslagi
from hukuk_mcp.dilekce.uslup import extract_notes, save_sample
from hukuk_mcp.markdown_util import match_boolean, paginate, split_maddeler
from hukuk_mcp.semantic import _parse_order, rerank, score_text
from hukuk_mcp.udf.reader import read_udf_text
from hukuk_mcp.udf.writer import build_content_xml, docx_to_udf, markdown_to_blocks, markdown_to_udf


def test_paginate_chunks():
    text = "a" * 12000
    first = paginate(text, 1, size=5000)
    assert first["total_pages"] == 3
    assert first["has_more"] is True
    assert len(first["content"]) == 5000
    last = paginate(text, 3, size=5000)
    assert last["has_more"] is False
    assert len(last["content"]) == 2000


def test_split_maddeler_and_boolean():
    text = "Önsöz\nMADDE 1- Evlilik.\nMADDE 166- Boşanma ve evlilik birliği."
    articles = split_maddeler(text)
    nos = [a["madde_no"] for a in articles]
    assert "1" in nos
    assert "166" in nos
    assert match_boolean("boşanma ve evlilik", "boşanma AND evlilik")
    assert not match_boolean("boşanma", "boşanma AND nafaka")
    assert match_boolean("boşanma davası", '"boşanma davası"')


def test_udf_roundtrip(tmp_path: Path):
    md = "T.C.\n\n**DAVA DİLEKÇESİ**\n\nDavacı talep eder."
    out = tmp_path / "ornek.udf"
    markdown_to_udf(md, out)
    assert out.exists()
    with out.open("rb") as fh:
        magic = fh.read(2)
    assert magic == b"PK"
    text = read_udf_text(out)
    assert "DAVA DİLEKÇESİ" in text
    assert "Davacı talep eder" in text


def test_dilekce_atif_slotlama():
    from hukuk_mcp.dilekce.atiflar import inject_atiflar, format_mevzuat_atiflari

    body = """HUKUKİ SEBEPLER
---------------
[placeholder]

DELİLLER
--------
1. [ ]
"""
    out = inject_atiflar(
        body,
        mevzuat=[{"madde_no": "166", "baslik": "Boşanma", "excerpt": "Evlilik birliği...", "mevzuat_id": "1"}],
        karar=[
            {
                "daire": "2. HD",
                "esas_no": "2023/1",
                "karar_no": "2024/2",
                "excerpt": "Boşanmaya karar...",
                "document_id": "abc",
            }
        ],
    )
    assert "Madde 166" in out
    assert "İÇTİHAT" in out
    assert "2023/1" in out
    assert "Evlilik birliği" in out
    drafted = dilekce_taslagi(
        "dava",
        konu="Boşanma",
        atif_mevzuat=[{"madde_no": "166", "baslik": "TMK", "excerpt": "x"}],
        atif_karar=[{"esas_no": "1", "karar_no": "2", "daire": "HD"}],
    )
    assert drafted["atiflar_yerlestirildi"] is True
    assert "Madde 166" in drafted["markdown"]
    assert "İÇTİHAT" in drafted["markdown"]
    assert format_mevzuat_atiflari([]) == ""


def test_dilekce_taslagi():
    result = dilekce_taslagi(
        "dava",
        mahkeme="Ankara 5. Aile Mahkemesi",
        davaci="A",
        davali="B",
        konu="Boşanma",
        vekil="Av. Test",
    )
    assert result["tur"] == "dava"
    assert "Ankara 5. Aile Mahkemesi" in result["markdown"]
    assert "SONUÇ VE İSTEM" in result["markdown"]
    assert "DAVACI\t\t:" in result["markdown"]
    assert "`NE" in result["markdown"]
    assert "arz ve talep ederiz" in result["markdown"].lower()
    assert "yazim_rehberi" in result
    assert len(result["yazim_rehberi"]) >= 5
    cevap = dilekce_taslagi("cevap", mahkeme="X")
    assert "kabul / kısmen kabul / red" in cevap["markdown"].lower() or "KABUL" in cevap["markdown"].upper() or "kabul" in cevap["markdown"]
    assert "ön itiraz" in cevap["markdown"].lower() or "Ön itiraz" in cevap["markdown"]
    icra = dilekce_taslagi("icra_itiraz", icra_dairesi="Ankara 1. İcra", takip_no="2024/1")
    assert "İcra Dairesi" in icra["markdown"]
    assert "2024/1" in icra["markdown"]
    bad = dilekce_taslagi("olmayan")
    assert "error" in bad


def test_docx_to_udf(tmp_path: Path):
    src = tmp_path / "dilekce.docx"
    doc = Document()
    doc.add_paragraph("T.C.")
    p = doc.add_paragraph()
    run = p.add_run("CEVAP DİLEKÇESİ")
    run.bold = True
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Davacı"
    table.cell(0, 1).text = "A"
    table.cell(1, 0).text = "Davalı"
    table.cell(1, 1).text = "B"
    doc.save(src)
    out = tmp_path / "dilekce.udf"
    docx_to_udf(src, out)
    text = read_udf_text(out)
    assert "CEVAP DİLEKÇESİ" in text
    assert "Davacı" in text
    xml = _udf_xml(out)
    assert 'bold="true"' in xml
    assert "<character" not in xml
    assert 'resolver="hvl-default"' in xml
    assert "<table" not in xml


def test_udf_bold_and_table():
    blocks = markdown_to_blocks("**Kalın başlık**\n\n| A | B |\n| --- | --- |\n| 1 | 2 |")
    xml = build_content_xml(blocks)
    assert 'bold="true"' in xml
    assert "<character" not in xml
    assert "<table" not in xml
    assert "A | B" in xml or "A | B" in xml.replace("\n", "")


def test_semantic_rerank():
    items = [
        {"baslik": "kira sözleşmesi feshi", "ozet": "tahliye"},
        {"baslik": "boşanma ve nafaka", "ozet": "TMK 166"},
        {"baslik": "ticari defterler", "ozet": "TTK"},
    ]
    ranked = rerank("boşanma nafaka", items)
    assert ranked[0]["baslik"].startswith("boşanma")
    assert score_text("boşanma", "boşanma davası") > score_text("boşanma", "ticaret sicili")


def test_parse_llm_order():
    assert _parse_order("İşte sıra: [2, 1, 3]", 3) == [2, 1, 3]
    assert _parse_order("[2, 1]", 3) == [2, 1, 3]
    assert _parse_order("anlamsız", 3) is None


def test_split_esas_karar():
    assert split_esas_karar("2024/1184") == ("2024", "1184")
    assert split_esas_karar("E. 2026/7078")[1] == "7078"
    assert split_esas_karar("") == ("", "")


def test_cache_roundtrip(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cache_put("doc:karar:abc:1", {"content": "metin", "page": 1}, ttl=60)
    hit = cache_get("doc:karar:abc:1")
    assert hit is not None
    assert hit["content"] == "metin"
    assert hit.get("_cached") is True


def test_resmi_id_and_kurumlar():
    assert split_resmi_id("yargitay:123") == ("yargitay", "123")
    assert split_resmi_id("resmi:danistay:99") == ("danistay", "99")
    assert "kik" in KURUMLAR
    assert "uyusmazlik" in KURUMLAR


def test_html_headers_single_accept():
    from hukuk_mcp.http import HttpClient

    client = HttpClient()
    headers = client._html_headers()
    accept_keys = [k for k in headers if k.lower() == "accept"]
    assert len(accept_keys) == 1
    assert "text/html" in headers[accept_keys[0]]
    assert "application/json" not in headers[accept_keys[0]]


def test_kik_ekap_form_helpers():
    from hukuk_mcp.clients.kurumlar import (
        _aspnet_fields,
        kik_iframe_url,
        kik_pager_target,
        kik_radio,
        kik_split_query,
        parse_kik_grid,
    )

    assert kik_split_query("2025/UH.II-1801") == ("2025/UH.II-1801", "")
    assert kik_split_query("hizmet alımı") == ("", "hizmet alımı")
    assert kik_split_query("hizmet", "2025/UH.II-1801") == ("2025/UH.II-1801", "")
    assert kik_radio("duzenleyici") == "rbDuzenleyici"
    assert kik_radio("") == "rbUyusmazlik"

    html = """
    <form>
      <input type="hidden" name="__PIT" value="tok" />
      <input type="radio" name="ctl00$ContentPlaceHolder1$kurulKararTip" value="rbUyusmazlik" checked />
      <input type="radio" name="ctl00$ContentPlaceHolder1$kurulKararTip" value="rbMahkeme" />
      <input type="submit" name="login" value="Giriş / Kayıt Yap" />
      <select name="ctl00$ContentPlaceHolder1$ddlYil">
        <option value="0" selected>Seçiniz</option>
        <option value="2025">2025</option>
      </select>
    </form>
    <table id="grdKurulKararSorguSonuc">
      <tr><th>Karar No</th></tr>
      <tr>
        <td><a href="javascript:__doPostBack('ctl00$ContentPlaceHolder1$grdKurulKararSorguSonuc$ctl03$btnOnizle','')"></a></td>
        <td><span id="lblKno">2025/UH.II-1801</span></td>
        <td><span id="lblKtar">20.08.2025</span></td>
        <td><span id="lblIdare">Ankara</span></td>
        <td><span id="lblSikayetci">A</span></td>
        <td><span id="lblIhale">İhale</span></td>
      </tr>
      <tr><td colspan="6">Toplam Kayıt Sayısı: 1</td></tr>
      <tr><td><a href="javascript:__doPostBack('ctl00$ContentPlaceHolder1$grdKurulKararSorguSonuc$ctl14$ctl04','')">2</a></td></tr>
    </table>
    <iframe src="KurulKararGoster.aspx?KararId=abc&KararMetni=def"></iframe>
    """
    fields = _aspnet_fields(html)
    assert fields["__PIT"] == "tok"
    assert fields["ctl00$ContentPlaceHolder1$kurulKararTip"] == "rbUyusmazlik"
    assert fields["ctl00$ContentPlaceHolder1$ddlYil"] == "0"
    assert "login" not in fields
    docs, total = parse_kik_grid(html)
    assert total == 1
    assert docs[0]["document_id"] == "kik:2025/UH.II-1801"
    assert docs[0]["karar_no"] == "2025/UH.II-1801"
    assert "btnOnizle" in docs[0]["onizle_target"]
    assert kik_pager_target(html, 2) == (
        "ctl00$ContentPlaceHolder1$grdKurulKararSorguSonuc$ctl14$ctl04",
        "",
    )
    assert kik_iframe_url(html, "https://ekap.kik.gov.tr/EKAP/Vatandas/KurulKararSorgu.aspx").endswith(
        "KurulKararGoster.aspx?KararId=abc&KararMetni=def"
    )


def test_uslup_and_dilekce(tmp_path: Path):
    sample = tmp_path / "eski.md"
    sample.write_text("T.C.\nAnkara 5. Aile Mahkemesi\n\nSONUÇ VE TALEP\nSaygılarımla arz ederim.\n", encoding="utf-8")
    notes = extract_notes(sample.read_text(encoding="utf-8"))
    assert notes["has_tc"] is True
    saved = save_sample(str(sample), label="aile", folder=str(tmp_path / "uslup"))
    assert saved.get("kaydedildi") is True
    drafted = dilekce_taslagi("cevap", uslup_notlari=notes["notlar"])
    assert drafted["uslup_uygulandi"] is True
    assert "ÜSLUP" in drafted["markdown"]


def _udf_xml(path: Path) -> str:
    import zipfile

    with zipfile.ZipFile(path) as zf:
        return zf.read("content.xml").decode("utf-8")
