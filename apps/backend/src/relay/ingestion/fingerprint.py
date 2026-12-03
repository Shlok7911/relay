"""Structural fingerprint of sheet names and headers.

The digest is a review key. ``Staff Code`` and ``staff_code`` are the same
header. Adding, removing, or renaming a header changes the digest. Column
order does not.
"""

import hashlib
from collections.abc import Iterable

from relay.registry.names import normalize_name


def structural_fingerprint(sheets: Iterable[tuple[str, Iterable[str]]]) -> str:
    lines: list[str] = []
    for sheet_name, headers in sheets:
        normalized = sorted(
            {token for header in headers if (token := normalize_name(header))}
        )
        lines.append(f"{sheet_name.casefold()}\t{','.join(normalized)}")
    payload = "\n".join(sorted(lines))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
