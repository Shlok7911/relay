"""Whitespace normalisation shared by extraction and chunking."""

import re

_BLANK_RUN = re.compile(r"\n{3,}")


def clean_text(value: str) -> str:
    text = value.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    return _BLANK_RUN.sub("\n\n", "\n".join(lines)).strip()
