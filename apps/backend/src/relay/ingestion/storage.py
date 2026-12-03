"""Store an upload under a generated name.

The original file name is kept on the job row for display. It is never used
as a path. ``.csv`` and ``.xlsx`` are the only accepted suffixes.
"""

import hashlib
import tempfile
import uuid
from pathlib import Path

from relay.core.config import get_settings

_ALLOWED = {".csv", ".xlsx"}
_MACROS = {".xlsm", ".xls"}


class StorageError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def inspect_filename(filename: str) -> str:
    if not isinstance(filename, str) or not filename.strip():
        raise StorageError("filename_rejected", "A file name is required.")
    if filename != filename.strip() or len(filename) > 255:
        raise StorageError(
            "filename_rejected",
            "The file name is empty or longer than 255 characters.",
        )
    if any(ord(char) < 32 for char in filename) or "/" in filename or "\\" in filename:
        raise StorageError(
            "filename_rejected",
            "The file name contains a path or control character.",
        )
    suffixes = [suffix.lower() for suffix in Path(filename).suffixes]
    if len(suffixes) > 1:
        raise StorageError(
            "double_extension",
            "Files with more than one extension are not accepted.",
        )
    if len(suffixes) != 1:
        raise StorageError("unsupported_type", "Only .csv and .xlsx files are accepted.")
    suffix = suffixes[0]
    if suffix in _MACROS:
        raise StorageError(
            "macro_rejected",
            "Macro and legacy Excel workbooks are not accepted.",
        )
    if suffix not in _ALLOWED:
        raise StorageError("unsupported_type", "Only .csv and .xlsx files are accepted.")
    if not Path(filename).stem.strip():
        raise StorageError("filename_rejected", "A file name is required.")
    return suffix


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_upload(temp_root: Path, workspace_id: str, job_id: str, suffix: str, data: bytes) -> tuple[Path, str]:
    directory = temp_root / workspace_id / job_id
    directory.mkdir(parents=True, exist_ok=True)
    generated = f"{uuid.uuid4().hex}{suffix}"
    path = directory / generated
    path.write_bytes(data)
    storage_key = f"{workspace_id}/{job_id}/{generated}"
    return path, storage_key


def discard_upload(path: Path) -> None:
    path.unlink(missing_ok=True)
    for parent in (path.parent, path.parent.parent):
        try:
            parent.rmdir()
        except OSError:
            return


def configured_temp_root() -> Path:
    configured = get_settings().temp_dir.strip()
    if configured:
        return Path(configured)
    return Path(tempfile.gettempdir()) / "relay"


def media_type_for(suffix: str) -> str:
    if suffix == ".csv":
        return "text/csv"
    if suffix == ".xlsx":
        return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    raise StorageError("unsupported_type", "Only .csv and .xlsx files are accepted.")
