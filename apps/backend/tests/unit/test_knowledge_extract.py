"""Extraction keeps only location metadata the file actually contains."""

from io import BytesIO

import pytest
from docx import Document

from relay.knowledge.errors import KnowledgeError
from relay.knowledge.extract import extract_blocks
from relay.knowledge.files import validate_document


def test_plain_text_has_no_page_or_section():
    blocks = extract_blocks(".txt", b"Bring receipts for every expense.\n")

    assert len(blocks) == 1
    assert blocks[0].page is None
    assert blocks[0].section is None
    assert "receipts" in blocks[0].text


def test_empty_text_has_no_blocks():
    assert extract_blocks(".txt", b" \n\n\t") == []


def test_markdown_keeps_the_heading_and_does_not_invent_a_page():
    blocks = extract_blocks(
        ".md",
        b"# Travel\n\nExpense reports are due within 30 days.\n",
    )

    assert [block.section for block in blocks] == ["Travel", "Travel"]
    assert all(block.page is None for block in blocks)
    assert blocks[1].text == "Expense reports are due within 30 days."


def test_docx_uses_the_heading_style_and_does_not_invent_a_page():
    document = Document()
    document.add_heading("Expenses", level=1)
    document.add_paragraph("Submit a receipt within 30 days.")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Limit"
    table.rows[0].cells[1].text = "50"
    buffer = BytesIO()
    document.save(buffer)

    blocks = extract_blocks(".docx", buffer.getvalue())

    assert blocks[0].section == "Expenses"
    assert blocks[0].page is None
    assert any("receipt" in block.text for block in blocks)
    assert any(block.text == "Limit | 50" for block in blocks)
    assert all(block.page is None for block in blocks)


def test_pdf_keeps_the_page_number_and_does_not_invent_a_section():
    blocks = extract_blocks(".pdf", _pdf("Expense reports are due within 30 days."))

    assert len(blocks) == 1
    assert blocks[0].page == 1
    assert blocks[0].section is None
    assert "30 days" in blocks[0].text


def test_spreadsheets_and_mismatched_bytes_are_rejected():
    with pytest.raises(KnowledgeError) as spreadsheet:
        validate_document("people.csv", b"a,b\n", max_bytes=1000)
    assert spreadsheet.value.code == "unsupported_type"

    with pytest.raises(KnowledgeError) as workbook:
        validate_document("people.xlsx", b"PK\x03\x04", max_bytes=1000)
    assert "Spreadsheets" in workbook.value.message

    with pytest.raises(KnowledgeError) as disguised:
        validate_document("notes.txt", b"%PDF-1.4 not text", max_bytes=1000)
    assert disguised.value.code == "unsupported_type"

    with pytest.raises(KnowledgeError) as empty:
        validate_document("notes.txt", b"", max_bytes=1000)
    assert empty.value.code == "empty_file"


def _pdf(text: str) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode("ascii"))
        output.extend(body)
        output.extend(b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(
        (
            f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(output)
