"""Accept a knowledge-library upload and keep the original bytes on disk.

The original file name is display metadata. It is never used as a path.
CSV and XLSX stay on the legacy import route and are rejected here.
"""

from pathlib import Path
from uuid import UUID

from relay.knowledge.errors import KnowledgeError
from relay.knowledge.extract import decode_text, docx_package

CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
}
_SPREADSHEETS = {".csv", ".xlsx", ".xls", ".xlsm"}


def validate_document(filename: str, data: bytes, *, max_bytes: int) -> str:
    suffix = _suffix(filename)
    if len(data) > max_bytes:
        raise KnowledgeError("too_large", "The file is larger than the upload limit.")
    if not data:
        raise KnowledgeError("empty_file", "The file is empty.")
    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise KnowledgeError("unsupported_type", "The file is not a PDF.")
        return suffix
    if suffix == ".docx":
        if not docx_package(data):
            raise KnowledgeError("unsupported_type", "The file is not a Word document.")
        return suffix
    if data.startswith(b"%PDF-") or data.startswith(b"PK"):
        raise KnowledgeError("unsupported_type", "The file contents do not match a text document.")
    decode_text(data)
    return suffix


def content_type_for(suffix: str) -> str:
    try:
        return CONTENT_TYPES[suffix]
    except KeyError as exc:
        raise KnowledgeError("unsupported_type", "Only PDF, Word, plain text, and Markdown files are accepted.") from exc


def store_document_bytes(root: Path, workspace_id: UUID, document_id: UUID, suffix: str, data: bytes) -> None:
    directory = root / "knowledge" / str(workspace_id) / str(document_id)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"source{suffix}").write_bytes(data)


def remove_document_files(root: Path, workspace_id: UUID, document_id: UUID) -> None:
    directory = (root / "knowledge" / str(workspace_id) / str(document_id)).resolve()
    root_resolved = root.resolve()
    if directory != root_resolved and root_resolved not in directory.parents:
        return
    if not directory.is_dir():
        return
    for path in directory.iterdir():
        if path.is_file():
            path.unlink(missing_ok=True)
    for parent in (directory, directory.parent):
        try:
            parent.rmdir()
        except OSError:
            return


def _suffix(filename: str) -> str:
    if not isinstance(filename, str) or not filename.strip():
        raise KnowledgeError("filename_rejected", "A file name is required.")
    if filename != filename.strip() or len(filename) > 255:
        raise KnowledgeError("filename_rejected", "The file name is empty or longer than 255 characters.")
    if any(ord(char) < 32 for char in filename) or "/" in filename or "\\" in filename:
        raise KnowledgeError("filename_rejected", "The file name contains a path or control character.")
    suffixes = [suffix.lower() for suffix in Path(filename).suffixes]
    if len(suffixes) != 1:
        if len(suffixes) > 1:
            raise KnowledgeError("double_extension", "Files with more than one extension are not accepted.")
        raise KnowledgeError("unsupported_type", "Only PDF, Word, plain text, and Markdown files are accepted.")
    suffix = suffixes[0]
    if suffix in _SPREADSHEETS:
        raise KnowledgeError(
            "unsupported_type",
            "Spreadsheets are not part of the knowledge library. Upload a PDF, Word, text, or Markdown file.",
        )
    if suffix not in CONTENT_TYPES:
        raise KnowledgeError("unsupported_type", "Only PDF, Word, plain text, and Markdown files are accepted.")
    if not Path(filename).stem.strip():
        raise KnowledgeError("filename_rejected", "A file name is required.")
    return suffix
