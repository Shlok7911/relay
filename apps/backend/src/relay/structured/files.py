"""Accept a CSV or XLSX upload and keep the original bytes on disk.

The original file name is display metadata. It is never used as a path.
"""

from pathlib import Path
from uuid import UUID

from relay.structured.errors import StructuredError

CONTENT_TYPES = {
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
_ALLOWED = {".csv", ".xlsx"}
_MACROS = {".xlsm", ".xls"}
MAX_DATA_ROWS = 100_000
MAX_COLUMNS = 500


def inspect_filename(filename: str) -> str:
    if not isinstance(filename, str) or not filename.strip():
        raise StructuredError("filename_rejected", "A file name is required.", status_code=400)
    if filename != filename.strip() or len(filename) > 255:
        raise StructuredError(
            "filename_rejected",
            "The file name is empty or longer than 255 characters.",
            status_code=400,
        )
    if any(ord(char) < 32 for char in filename) or "/" in filename or "\\" in filename:
        raise StructuredError(
            "filename_rejected",
            "The file name contains a path or control character.",
            status_code=400,
        )
    suffixes = [suffix.lower() for suffix in Path(filename).suffixes]
    if len(suffixes) > 1:
        raise StructuredError(
            "double_extension",
            "Files with more than one extension are not accepted.",
            status_code=400,
        )
    if len(suffixes) != 1:
        raise StructuredError(
            "unsupported_type",
            "Only .csv and .xlsx files are accepted.",
            status_code=400,
        )
    suffix = suffixes[0]
    if suffix in _MACROS:
        raise StructuredError(
            "macro_rejected",
            "Macro and legacy Excel workbooks are not accepted.",
            status_code=400,
        )
    if suffix not in _ALLOWED:
        raise StructuredError(
            "unsupported_type",
            "Only .csv and .xlsx files are accepted.",
            status_code=400,
        )
    if not Path(filename).stem.strip():
        raise StructuredError("filename_rejected", "A file name is required.", status_code=400)
    return suffix


def content_type_for(suffix: str) -> str:
    try:
        return CONTENT_TYPES[suffix]
    except KeyError as exc:
        raise StructuredError(
            "unsupported_type",
            "Only .csv and .xlsx files are accepted.",
            status_code=400,
        ) from exc


def storage_key_for(workspace_id: UUID, version_id: UUID, suffix: str) -> str:
    return f"structured/{workspace_id}/{version_id}/source{suffix}"


def store_dataset_bytes(root: Path, storage_key: str, data: bytes) -> None:
    path = _checked_path(root, storage_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def remove_dataset_files(root: Path, storage_key: str) -> None:
    path = _checked_path(root, storage_key)
    if path.is_file():
        path.unlink()
    for parent in (path.parent, path.parent.parent):
        try:
            parent.rmdir()
        except OSError:
            return


def _checked_path(root: Path, storage_key: str) -> Path:
    parts = Path(storage_key).parts
    if len(parts) != 4 or parts[0] != "structured" or Path(storage_key).is_absolute():
        raise StructuredError("storage_rejected", "The stored file reference is not valid.")
    path = (root / storage_key).resolve()
    root_resolved = root.resolve()
    if path != root_resolved and root_resolved not in path.parents:
        raise StructuredError("storage_rejected", "The stored file reference is not valid.")
    return path
