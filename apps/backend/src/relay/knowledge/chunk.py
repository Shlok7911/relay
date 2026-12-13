"""Split extracted blocks into ordered chunks.

LangChain's recursive splitter keeps paragraph and line breaks when they fit.
Chunks never cross a page or a heading: those boundaries are the citation
metadata, and overlap stays inside one block group.
"""

from dataclasses import dataclass

from langchain_text_splitters import RecursiveCharacterTextSplitter

from relay.knowledge.extract import TextBlock
from relay.knowledge.text import clean_text


@dataclass(frozen=True)
class ChunkDraft:
    index: int
    content: str
    page: int | None
    section: str | None


def chunk_blocks(blocks: list[TextBlock], *, chunk_size: int, overlap: int) -> list[ChunkDraft]:
    if chunk_size < 1 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("Chunk size must be positive and larger than the overlap.")
    drafts: list[ChunkDraft] = []
    for page, section, text in _groups(blocks):
        for piece in _split(text, chunk_size, overlap):
            drafts.append(ChunkDraft(index=len(drafts), content=piece, page=page, section=section))
    return drafts


def _groups(blocks: list[TextBlock]) -> list[tuple[int | None, str | None, str]]:
    grouped: list[tuple[int | None, str | None, list[str]]] = []
    for block in blocks:
        text = clean_text(block.text)
        if not text:
            continue
        page = block.page if isinstance(block.page, int) and not isinstance(block.page, bool) and block.page >= 1 else None
        section = block.section.strip() if isinstance(block.section, str) and block.section.strip() else None
        if grouped and grouped[-1][0] == page and grouped[-1][1] == section:
            grouped[-1][2].append(text)
            continue
        grouped.append((page, section, [text]))
    return [(page, section, "\n\n".join(parts)) for page, section, parts in grouped]


def _split(text: str, chunk_size: int, overlap: int) -> list[str]:
    if len(text) <= chunk_size:
        return [text]
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=overlap,
        length_function=len,
        separators=["\n\n", "\n", " ", ""],
        keep_separator=False,
    )
    pieces = [piece.strip() for piece in splitter.split_text(text) if piece.strip()]
    if not pieces:
        raise ValueError("The document text could not be split.")
    return pieces
