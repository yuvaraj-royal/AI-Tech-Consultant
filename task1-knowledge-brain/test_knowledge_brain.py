from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from chunking import chunk_article
from vector_store import VectorStore


def article(number, content):
    return {
        "url": f"https://example.com/articles/{number}",
        "title": f"Article {number}",
        "content": content,
        "images": ["https://example.com/picture.png"],
    }


class TestEmbedder:
    def encode(self, texts):
        return [[1.0, 0.0] if "categories" in text else [0.0, 1.0] for text in texts]


class KnowledgeBrainTests(unittest.TestCase):
    def test_guide_search_scores_expansion_against_original_question(self):
        store = object.__new__(VectorStore)
        store.collection = Mock()
        store.collection.count.return_value = 3
        store.embedder = Mock()
        store.embedder.encode.return_value = [[1., 0.], [0., 1.]]
        meta = dict(title="Settings Text Labels", images="[]", position=0)
        store.collection.query.return_value = dict(
            ids=[["original"], ["wrong", "guide"]], distances=[[0.2], [0., 0.1]],
            documents=[["Original"], ["Unrelated", "Click Save."]],
            metadatas=[[meta], [meta, meta]], embeddings=[[[1., 0.]], [[0., 1.], [.8, .6]]])
        hits = store.search("How can I edit public text labels?")
        self.assertEqual([h["text"] for h in hits], ["Click Save.", "Original"])
        self.assertAlmostEqual(hits[0]["distance"], 0.2)

    def test_chunk_boundary_overlap_and_metadata(self):
        source = article(1, "one two three four five six. seven eight nine ten eleven")
        chunks = chunk_article(source, size=8, overlap=2)
        self.assertEqual([chunk.text for chunk in chunks], [
            "one two three four five six.", "five six. seven eight nine ten eleven"
        ])
        for position, chunk in enumerate(chunks):
            self.assertEqual(chunk.position, position)
            self.assertEqual(chunk.title, source["title"])
            self.assertEqual(chunk.source_url, source["url"])
            self.assertEqual(chunk.images, source["images"])
        self.assertEqual(chunk_article(article(2, "  \n")), [])
        with self.assertRaises(ValueError):
            chunk_article(source, size=2, overlap=2)

    def test_index_search_and_reindex(self):
        sources = [article(i, "Import members") for i in range(6)]
        sources.append(article(6, "Import categories from a CSV file"))
        with tempfile.TemporaryDirectory() as path:
            store = VectorStore(Path(path), TestEmbedder())
            self.assertEqual(store.search("categories"), [])
            self.assertEqual(store.index(sources), 7)
            reopened = VectorStore(Path(path), TestEmbedder())
            self.assertEqual(reopened.index(sources), 0)
            self.assertEqual(reopened.collection.count(), 7)
            hits = reopened.search("How do I import categories?")
            self.assertEqual(len(hits), 5)
            best = hits[0]
            self.assertEqual(best["text"], sources[6]["content"])
            self.assertEqual(best["source_url"], sources[6]["url"])
            self.assertEqual(best["title"], sources[6]["title"])
            self.assertEqual(best["images"], sources[6]["images"])

            sources[6]["content"] = "Updated categories instructions"
            self.assertEqual(reopened.index(sources), 1)
            self.assertEqual(reopened.collection.count(), 7)
            self.assertEqual(reopened.search("categories")[0]["text"], sources[6]["content"])
            with self.assertRaises(ValueError):
                reopened.search("   ")
            # Release the persistent handles before removing SQLite files on Windows.
            reopened.client.close()
            store.client.close()


if __name__ == "__main__":
    unittest.main()
