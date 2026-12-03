"""Find the header row and align data rows beneath it.

A leading row with a single filled cell is a title banner when the next
non-empty row has several short names. That banner is not the header.
"""

from relay.schemas.dataset import DiscoveredSheet, RawTable


def discover_table(table: RawTable) -> DiscoveredSheet | None:
    occupied = [
        (index, row)
        for index, row in enumerate(table.rows)
        if any(cell.strip() for cell in row)
    ]
    if not occupied:
        return None
    header_index, header_row = occupied[0]
    if len(occupied) > 1 and _is_title_banner(header_row, occupied[1][1]):
        header_index, header_row = occupied[1]
    headers = _headers(header_row)
    if not headers:
        return None
    width = len(headers)
    data: list[tuple[str, ...]] = []
    source_rows: list[int] = []
    for index, row in enumerate(table.rows):
        if index <= header_index or not any(cell.strip() for cell in row):
            continue
        data.append(_align(row, width))
        source_rows.append(index)
    return DiscoveredSheet(
        name=table.name,
        header_row=header_index,
        headers=tuple(headers),
        rows=tuple(data),
        source_rows=tuple(source_rows),
    )


def _is_title_banner(row: tuple[str, ...], following: tuple[str, ...]) -> bool:
    filled = [cell.strip() for cell in row if cell.strip()]
    following_filled = [cell.strip() for cell in following if cell.strip()]
    return len(filled) == 1 and len(following_filled) >= 2


def _headers(row: tuple[str, ...]) -> list[str]:
    names: list[str] = []
    seen: dict[str, int] = {}
    for index, cell in enumerate(row, start=1):
        name = cell.strip() or f"column_{index}"
        count = seen.get(name, 0) + 1
        seen[name] = count
        names.append(name if count == 1 else f"{name} ({count})")
    while names and names[-1].startswith("column_"):
        names.pop()
    return names


def _align(row: tuple[str, ...], width: int) -> tuple[str, ...]:
    cells = [cell.strip() for cell in row[:width]]
    if len(cells) < width:
        cells.extend("" for _ in range(width - len(cells)))
    return tuple(cells)
