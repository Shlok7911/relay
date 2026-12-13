"""Read citation fields that extraction actually produced.

Missing page or section stays missing. A heading is never guessed from the
chunk text, and a page number is never guessed from a character offset.
"""


def page_number(metadata: object) -> int | None:
    if not isinstance(metadata, dict):
        return None
    page = metadata.get("page")
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        return None
    return page


def section_name(metadata: object) -> str | None:
    if not isinstance(metadata, dict):
        return None
    section = metadata.get("section")
    if not isinstance(section, str):
        return None
    cleaned = section.strip()
    return cleaned or None
