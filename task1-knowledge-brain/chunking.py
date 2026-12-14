"""Split article text while preserving its source metadata."""

from dataclasses import dataclass
import re


@dataclass
class Chunk:
    text: str
    title: str
    source_url: str
    images: list[str]
    position: int


def chunk_article(article: dict, size: int = 120, overlap: int = 20) -> list[Chunk]:
    if not 0 <= overlap < size:
        raise ValueError("Require 0 <= overlap < size")

    content = article["content"]
    words = list(re.finditer(r"\S+", content))
    chunks = []
    start = 0
    while start < len(words):
        end = min(start + size, len(words))
        if end < len(words):
            # Prefer a sentence or line ending near the end of the window.
            earliest = start + max(overlap + 1, size * 3 // 4)
            for boundary in range(end, earliest - 1, -1):
                before, after = words[boundary - 1], words[boundary]
                if before[0].endswith((".", "!", "?")) or "\n" in content[before.end():after.start()]:
                    end = boundary
                    break
        chunks.append(Chunk(
            content[words[start].start():words[end - 1].end()],
            article["title"], article["url"], list(article["images"]), len(chunks),
        ))
        if end == len(words):
            break
        start = end - overlap
    return chunks
