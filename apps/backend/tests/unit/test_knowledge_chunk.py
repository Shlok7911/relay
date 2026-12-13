"""Chunk order, overlap, and the metadata each chunk is allowed to keep."""

from relay.knowledge.chunk import chunk_blocks
from relay.knowledge.extract import TextBlock


def test_empty_and_whitespace_documents_have_no_chunks():
    assert chunk_blocks([], chunk_size=40, overlap=8) == []
    assert chunk_blocks([TextBlock("  \n\n ")], chunk_size=40, overlap=8) == []


def test_a_short_document_stays_one_chunk_without_invented_location():
    chunks = chunk_blocks([TextBlock("Hello policy.")], chunk_size=80, overlap=10)

    assert len(chunks) == 1
    assert chunks[0].index == 0
    assert chunks[0].content == "Hello policy."
    assert chunks[0].page is None
    assert chunks[0].section is None


def test_long_text_overlaps_and_stays_in_order():
    text = " ".join(f"w{index:03d}" for index in range(40))
    chunks = chunk_blocks([TextBlock(text)], chunk_size=48, overlap=12)

    assert len(chunks) >= 2
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))
    assert all(len(chunk.content) <= 48 for chunk in chunks)
    shared = [
        _shared_edge(left.content, right.content)
        for left, right in zip(chunks, chunks[1:])
    ]
    assert any(len(item) >= 4 for item in shared)


def test_overlap_can_be_turned_off():
    text = " ".join(f"w{index:03d}" for index in range(30))
    chunks = chunk_blocks([TextBlock(text)], chunk_size=40, overlap=0)

    assert len(chunks) >= 2
    for left, right in zip(chunks, chunks[1:]):
        assert _shared_edge(left.content, right.content) == ""


def test_page_and_section_stay_with_the_text_that_produced_them():
    chunks = chunk_blocks(
        [
            TextBlock("Alpha policy text.", page=1, section=None),
            TextBlock("Bring receipts for every expense claim.", page=2, section="Expenses"),
        ],
        chunk_size=80,
        overlap=0,
    )

    alpha = [chunk for chunk in chunks if "Alpha" in chunk.content]
    expense = [chunk for chunk in chunks if "receipts" in chunk.content]
    assert alpha and all(chunk.page == 1 and chunk.section is None for chunk in alpha)
    assert expense and all(chunk.page == 2 and chunk.section == "Expenses" for chunk in expense)
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))
    assert all("Alpha" not in chunk.content or "receipts" not in chunk.content for chunk in chunks)


def _shared_edge(left: str, right: str) -> str:
    limit = min(len(left), len(right))
    for size in range(limit, 0, -1):
        if left[-size:] == right[:size]:
            return left[-size:]
    return ""
