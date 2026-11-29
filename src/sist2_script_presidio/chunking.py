"""Bounded, deterministic Unicode text chunking."""

from collections.abc import Iterator


def text_chunks(text: str, chunk_chars: int, overlap_chars: int) -> Iterator[str]:
    """Yield overlapping chunks with whitespace-aware boundaries and full coverage."""
    if chunk_chars < 1 or not 0 <= overlap_chars < chunk_chars:
        raise ValueError("chunk and overlap sizes are invalid")
    start = 0
    length = len(text)
    while start < length:
        end = min(start + chunk_chars, length)
        if end < length:
            boundary = max(
                text.rfind("\n", start + chunk_chars // 2, end),
                text.rfind(" ", start + chunk_chars // 2, end),
                text.rfind("\t", start + chunk_chars // 2, end),
            )
            if boundary > start:
                end = boundary + 1
        yield text[start:end]
        if end == length:
            break
        start = max(start + 1, end - overlap_chars)
