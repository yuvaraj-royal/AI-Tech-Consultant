"""Index a scraper checkpoint or search a persistent collection."""

import argparse
from dataclasses import asdict
import hashlib
import json
import math
import re
from pathlib import Path

import chromadb

from chunking import chunk_article


DATA_DIR = Path(__file__).resolve().parent / "data"
COLLECTION_NAME = "knowledge_brain_minilm"


def guide_queries(question):
    """Expand product vocabulary for setup questions, without changing the cutoff."""
    text = question.casefold()
    if re.search(r"\b(labels?|wording)\b", text) and re.search(
            r"\b(text|language|button|public|site|directory|translate|headings?)\b", text) and re.search(
            r"\b(change|edit|rename|settings|translate|customize)\b", text):
        return ["Settings Text Labels search edit text label wording save changes"]
    if "free" not in text and re.search(r"\b(paid|pricing|price|payments?)\b", text) and re.search(
            r"\bmembership plans?\b", text) and re.search(
            r"\b(create|creating|set up|setup|configure|add|pricing)\b", text):
        return ["Setting up one time payments membership plans paid",
                "Setting up recurring payments membership plans sign up price",
                "Finance Membership Plans Overview actions clone membership plan"]
    return []


class VectorStore:
    def __init__(self, path: Path, embedder, *, create: bool = True):
        self.client = chromadb.PersistentClient(path=str(path))
        if create:
            self.collection = self.client.get_or_create_collection(
                name=COLLECTION_NAME,
                configuration={"hnsw": {"space": "cosine"}},
                embedding_function=None,
            )
        else:
            self.collection = self.client.get_collection(COLLECTION_NAME, embedding_function=None)
        self.embedder = embedder

    def index(self, articles: list[dict]) -> int:
        indexed = 0
        for article in articles:
            records = self.collection.get(
                where={"source_url": article["url"]}, include=[]
            )
            existing = {chunk_id for chunk_id in records["ids"] if not chunk_id.startswith("image:")}
            current = set()
            ids, metadatas, documents = [], [], []
            for chunk in chunk_article(article):
                payload = json.dumps(asdict(chunk), sort_keys=True, ensure_ascii=False)
                chunk_id = hashlib.sha256(payload.encode("utf-8")).hexdigest()
                current.add(chunk_id)
                if chunk_id in existing:
                    continue
                ids.append(chunk_id)
                documents.append(chunk.text)
                metadatas.append({
                    "title": chunk.title, "source_url": chunk.source_url,
                    "images": json.dumps(chunk.images), "position": chunk.position,
                })
            if ids:
                inputs = [f"{article['title']}\n{text}" for text in documents]
                self.collection.upsert(
                    ids=ids, embeddings=self.embedder.encode(inputs),
                    documents=documents, metadatas=metadatas,
                )
                indexed += len(ids)
            if stale := existing - current:
                self.collection.delete(ids=sorted(stale))
        return indexed

    def image_ids(self) -> set[str]:
        return set(self.collection.get(where={"kind": "image"}, include=[])["ids"])

    def index_image(self, image_id, article, url, position, context, text):
        metadata = {
            "kind": "image", "title": article["title"], "source_url": article["url"],
            "images": json.dumps([url]), "position": position,
            "image_url": url, "article_context": context,
            "image_context_kind": (
                "nearby" if article.get("image_contexts", {}).get(url) else "article_excerpt"
            ),
        }
        self.collection.upsert(
            ids=[image_id], documents=[text], metadatas=[metadata],
            embeddings=self.embedder.encode([f"{article['title']}\n{text}\n{context}"]),
        )

    def search(self, question: str) -> list[dict]:
        question = question.strip()
        if not question:
            raise ValueError("Enter a search question")
        count = self.collection.count()
        if not count:
            return []
        guides = guide_queries(question)
        vectors = self.embedder.encode([question, *guides])
        results = self.collection.query(
            query_embeddings=vectors,
            n_results=min(5, count),
            include=["documents", "metadatas", "distances"] + (["embeddings"] if guides else []),
        )
        selected = {}
        def take(row, limit):
            added = 0
            indexes = range(len(results["ids"][row]))
            if row:
                # Prefer the guide itself over a list of links to that guide.
                terms = set(guides[row - 1].lower().split())
                def rank(i):
                    meta = results["metadatas"][row][i]
                    title = " ".join(re.findall(r"\w+", meta["title"].lower()))
                    return (not guides[row-1].lower().startswith(title),
                            -len(terms.intersection(title.split())), meta["position"])
                indexes = sorted(indexes, key=rank)
            for i in indexes:
                key = results["ids"][row][i]
                if key in selected or len(selected) == 5:
                    continue
                metadata = results["metadatas"][row][i]
                distance = results["distances"][row][i]
                if row:
                    # Never score against the easier, expanded query.
                    a, b = vectors[0], results["embeddings"][row][i]
                    norm = math.hypot(*a) * math.hypot(*b)
                    distance = max(0., min(2., 1 - sum(x*y for x, y in zip(a, b)) / norm)) if norm else 2.
                    if distance > 0.65 or "changelog" in metadata["title"].lower():
                        continue
                selected[key] = {**metadata, "images": json.loads(metadata["images"]),
                                 "text": results["documents"][row][i], "distance": distance}
                added += 1
                if added == limit:
                    break

        # Keep the most relevant original result unless it is specifically a
        # free-plan walkthrough for a paid-only request.
        first = results["documents"][0][0].lower()
        if len(guides) == 3 and "set up free membership plans" not in first:
            take(0, 1)
        for row in range(1, len(vectors)):
            take(row, 4 if len(guides) == 1 else 2)
        take(0, 5)
        return list(selected.values())

    def remove(self, source_url: str) -> None:
        self.collection.delete(where={"source_url": source_url})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=DATA_DIR / "chroma")
    commands = parser.add_subparsers(dest="command", required=True)
    index = commands.add_parser("index")
    index.add_argument("--articles", type=Path, default=DATA_DIR / "articles.json")
    search = commands.add_parser("search")
    search.add_argument("question")
    args = parser.parse_args()

    from embeddings import Embedder

    store = VectorStore(args.store, Embedder())
    if args.command == "index":
        articles = json.loads(args.articles.read_text(encoding="utf-8"))
        print(f"Indexed {store.index(articles)} new or changed chunks.")
    else:
        print(json.dumps(store.search(args.question), indent=2))


if __name__ == "__main__":
    main()
