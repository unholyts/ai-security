"""Оформление отчёта, согласованное с предыдущими лабораторными работами."""
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.shared import Cm, Pt, RGBColor
TITLE = "GEO и аудит представленности компании в ответах ИИ-поисковых систем"

def new_document(author, group, year):
    doc = Document()
    doc.core_properties.author = author
    doc.core_properties.title = f"Лабораторная работа № 13. {TITLE}"
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin, section.right_margin = Cm(3), Cm(1.5)
    section.top_margin, section.bottom_margin = Cm(2), Cm(2)
    section.different_first_page_header_footer = True
    for name in ("Normal", "Title", "Heading 1", "Heading 2", "Caption", "Footer", "List Bullet"):
        style = doc.styles[name]
        style.font.name = "Times New Roman"
        style.font.color.rgb = RGBColor.from_string("000000")
        style.font.size = Pt({"Title": 18, "Heading 1": 15, "Heading 2": 13,
                              "Caption": 10, "Footer": 10}.get(name, 12))
        fonts = style.element.get_or_add_rPr().rFonts
        for key in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn(f"w:{key}"), None)
        for key in ("ascii", "hAnsi", "eastAsia", "cs"):
            fonts.set(qn(f"w:{key}"), "Times New Roman")
        style.paragraph_format.line_spacing = 1.13
        style.paragraph_format.space_after = Pt(6)
    doc.styles["Caption"].paragraph_format.keep_with_next = True
    doc.styles["Heading 2"].paragraph_format.space_before = Pt(7)
    for border in doc.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
    for line in (
        "Министерство науки и высшего образования Российской Федерации",
        "Федеральное государственное бюджетное образовательное учреждение высшего образования",
        "«Сибирский государственный автомобильно-дорожный университет (СибАДИ)»",
        "Институт информационных систем, экономики и управления",
        "Кафедра информационной безопасности",
    ):
        doc.add_paragraph(line).alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = doc.add_paragraph("ОТЧЁТ", "Title")
    p.paragraph_format.space_before = Pt(81)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for line, style in (
        ("по лабораторной работе № 13", "Heading 1"),
        (TITLE, "Normal"),
        ("по дисциплине «Искусственный интеллект и защита информации»", "Normal"),
    ):
        doc.add_paragraph(line, style).alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(8.7)
    p.paragraph_format.space_before = Pt(64)
    p.add_run(f"Выполнил студент группы {group or '__________'}\n{author}").bold = True
    p.add_run(f"\n\nПреподаватель В. А. Мазур\n«___» _____________ {year} г.")
    p = doc.add_paragraph(f"Омск {year}")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(75)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)
    doc.add_page_break()
    return doc

def paragraph(doc, *lines):
    for line in lines:
        doc.add_paragraph(line)

def table(doc, caption, titles, data, widths):
    doc.add_paragraph(caption, "Caption")
    grid = doc.add_table(rows=1, cols=len(titles))
    grid.style, grid.autofit = "Table Grid", False
    for col, width in zip(grid.columns, widths, strict=True):
        col.width = Cm(width)
    header = grid.rows[0]
    header._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for cell, label in zip(header.cells, titles, strict=True):
        cell.text = label
        shade = OxmlElement("w:shd")
        shade.set(qn("w:fill"), "E8EEF4")
        cell._tc.get_or_add_tcPr().append(shade)
    for values in data:
        row = grid.add_row()
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = str(value)
    for index, row in enumerate(grid.rows):
        for cell, width in zip(row.cells, widths, strict=True):
            cell.width = Cm(width)
            for p in cell.paragraphs:
                p.paragraph_format.space_before = Pt(3)
                p.paragraph_format.space_after = Pt(3)
                p.paragraph_format.line_spacing = 1.05
                p.paragraph_format.keep_with_next = index == 0
                for run in p.runs:
                    run.font.size, run.bold = Pt(10.5), index == 0
    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = Pt(5)
    p.paragraph_format.space_after = Pt(2)

def source_link(doc, label, url):
    p = doc.add_paragraph(style="List Bullet")
    relationship = p.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), relationship)
    run = OxmlElement("w:r")
    label_node = OxmlElement("w:t")
    label_node.text = label
    run.append(label_node)
    link.append(run)
    p._p.append(link)
