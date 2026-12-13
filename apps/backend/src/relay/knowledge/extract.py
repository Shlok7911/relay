"""Turn a supported file into text blocks with only real location metadata.

PDF pages come from the reader. Word and Markdown headings become the
section. Plain text has neither, and this module does not invent them.
"""

import zipfile
from dataclasses import dataclass
from io import BytesIO

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from relay.knowledge.errors import KnowledgeError
from relay.knowledge.text import clean_text


@dataclass(frozen=True)
class TextBlock:
    text: str
    page: int | None = None
    section: str | None = None


def extract_blocks(suffix: str, data: bytes) -> list[TextBlock]:
    if suffix == ".pdf":
        return _pdf(data)
    if suffix == ".docx":
        return _docx(data)
    if suffix in {".txt", ".md", ".markdown"}:
        return _plain(data, markdown=suffix != ".txt")
    raise KnowledgeError("unsupported_type", "Only PDF, Word, plain text, and Markdown files are accepted.")


def decode_text(data: bytes) -> str:
    if b"\x00" in data:
        raise KnowledgeError("unsupported_type", "The file is not a text document.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise KnowledgeError("unsupported_type", "Text documents must be UTF-8.") from exc


def _pdf(data: bytes) -> list[TextBlock]:
    try:
        reader = PdfReader(BytesIO(data))
    except PdfReadError as exc:
        raise KnowledgeError("unreadable_pdf", "The PDF could not be read.") from exc
    if reader.is_encrypted:
        raise KnowledgeError("encrypted_pdf", "Encrypted PDF files are not accepted.")
    blocks: list[TextBlock] = []
    for index, page in enumerate(reader.pages, start=1):
        try:
            raw = page.extract_text() or ""
        except Exception as exc:
            raise KnowledgeError("unreadable_pdf", "The PDF could not be read.") from exc
        text = clean_text(raw)
        if text:
            blocks.append(TextBlock(text=text, page=index, section=None))
    return blocks


def _docx(data: bytes) -> list[TextBlock]:
    from docx import Document
    from docx.opc.exceptions import PackageNotFoundError

    try:
        document = Document(BytesIO(data))
    except (PackageNotFoundError, ValueError, KeyError) as exc:
        raise KnowledgeError("unreadable_docx", "The Word document could not be read.") from exc
    blocks: list[TextBlock] = []
    section: str | None = None
    for paragraph in document.paragraphs:
        text = clean_text(paragraph.text)
        if not text:
            continue
        style = paragraph.style.name if paragraph.style is not None and paragraph.style.name else ""
        if style.lower().startswith("heading"):
            section = text
        blocks.append(TextBlock(text=text, page=None, section=section))
    for table in document.tables:
        for row in table.rows:
            cells = [clean_text(cell.text) for cell in row.cells]
            line = " | ".join(cell for cell in cells if cell)
            if line:
                blocks.append(TextBlock(text=line, page=None, section=section))
    return blocks


def _plain(data: bytes, *, markdown: bool) -> list[TextBlock]:
    text = decode_text(data)
    if not markdown:
        cleaned = clean_text(text)
        if not cleaned:
            return []
        return [TextBlock(text=cleaned, page=None, section=None)]
    return _markdown(text)


def _markdown(text: str) -> list[TextBlock]:
    blocks: list[TextBlock] = []
    section: str | None = None
    paragraph: list[str] = []

    def flush() -> None:
        cleaned = clean_text("\n".join(paragraph))
        paragraph.clear()
        if cleaned:
            blocks.append(TextBlock(text=cleaned, page=None, section=section))

    for line in text.split("\n"):
        heading = _heading(line)
        if heading is not None:
            flush()
            section = heading
            blocks.append(TextBlock(text=heading, page=None, section=heading))
            continue
        if not line.strip():
            flush()
            continue
        paragraph.append(line)
    flush()
    return blocks


def _heading(line: str) -> str | None:
    stripped = line.strip()
    marks, separator, rest = stripped.partition(" ")
    if separator != " " or not marks or len(marks) > 6 or any(char != "#" for char in marks):
        return None
    title = rest.strip()
    return title or None


def docx_package(data: bytes) -> bool:
    if not data.startswith(b"PK"):
        return False
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            names = set(archive.namelist())
    except zipfile.BadZipFile:
        return False
    return "word/document.xml" in names
