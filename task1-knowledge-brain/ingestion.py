"""Incrementally ingest the scraper's atomic JSON checkpoints."""

import asyncio
import json
import logging
import os
from time import sleep

from filelock import FileLock, Timeout
from pydantic import BaseModel, Field

from state import utc_now
from website_ingestion import content_hash, refresh_website


logger = logging.getLogger(__name__)


class Article(BaseModel):
    url: str
    title: str
    content: str
    images: list[str]
    image_contexts: dict[str, str] = Field(default_factory=dict)
    image_metadata: dict[str, dict[str, str]] = Field(default_factory=dict)


def retry(operation):
    for attempt in range(3):
        try:
            return operation()
        except Exception:
            if attempt == 2:
                raise
            sleep(2**attempt)


class Ingestion:
    def __init__(self, store, state, source, store_path, prune=False, website_limit=0):
        self.store = store
        self.state = state
        self.source = source
        self.scope = json.dumps([str(store_path.resolve()), str(source.resolve())])
        self.prune = prune
        if website_limit < 0:
            raise ValueError("KNOWLEDGE_BRAIN_WEBSITE_LIMIT cannot be negative")
        self.website_limit = website_limit
        self.image_limit = int(os.getenv("IMAGE_INGESTION_LIMIT", "0"))
        if self.image_limit < 0:
            raise ValueError("IMAGE_INGESTION_LIMIT cannot be negative")
        # Use a lock beside the vector database so workers sharing it serialize writes.
        self.lock = FileLock(str(store_path.resolve() / ".ingestion.lock"))
        self.task = None
        self.last = {"status": "idle", "started_at": None, "finished_at": None,
                     "indexed": 0, "unchanged": 0, "removed": 0, "failed": 0, "error": None,
                     "images": None, "website": None}
        self.last.update(self.state.last_ingestion(self.scope) or {})

    def start(self):
        if self.task is not None and not self.task.done():
            return False
        try:
            self.lock.acquire(timeout=0)
        except Timeout:
            return False
        self.last = dict.fromkeys(self.last)
        self.last.update(status="running", started_at=utc_now(),
                         indexed=0, unchanged=0, removed=0, failed=0)
        self.task = asyncio.create_task(self.run())
        return True

    async def run(self):
        logger.info("Ingestion started (website article limit: %s)", self.website_limit)
        try:
            result = await asyncio.to_thread(self.ingest)
            failed = (result["failed"] or result.get("images", {}).get("failed")
                      or result.get("website", {}).get("failed"))
            self.last.update(result, status="partial_failure" if failed else "succeeded")
        except Exception:
            logger.exception("Ingestion job failed")
            self.last.update(status="failed", error="ingestion_failed")
        finally:
            self.last["finished_at"] = utc_now()
            try:
                self.state.record_ingestion(self.scope, self.last)
            except Exception:
                logger.exception("Could not save ingestion summary")
            finally:
                self.lock.release()
            logger.info("Ingestion finished: %s", self.last)

    def ingest(self):
        payload = retry(lambda: json.loads(self.source.read_text(encoding="utf-8-sig")))
        if not isinstance(payload, list) or not payload:
            raise ValueError("Ingestion requires a nonempty article snapshot")
        articles = {}
        for item in payload:
            article = Article.model_validate(item).model_dump()
            if not article["url"].strip() or article["url"] in articles:
                raise ValueError("Invalid or duplicate article in snapshot")
            articles[article["url"]] = article

        # The scraper owns the JSON snapshot. Refreshes are saved separately.
        for url, record in self.state.website_articles(self.scope).items():
            if record["article"] is not None:
                articles[url] = Article.model_validate_json(record["article"]).model_dump()
        hashes = self.state.hashes(self.scope)
        counts = dict(indexed=0, unchanged=0, removed=0, failed=0)
        if self.website_limit:
            try:
                counts["website"] = asyncio.run(refresh_website(
                    self.state, self.scope, articles, self.website_limit,
                ))
            except Exception as exc:
                logger.warning("Website refresh could not complete (%s)", type(exc).__name__)
                counts["website"] = {"failed": 1, "error": "website_refresh_failed"}
        for url, article in articles.items():
            text_fields = {
                key: value for key, value in article.items()
                if key not in {"image_contexts", "image_metadata"}
            }
            digest = content_hash(text_fields)
            if hashes.get(url) == digest:
                counts["unchanged"] += 1
                continue
            if self.apply(url, digest, lambda: self.store.index([text_fields])):
                counts["indexed"] += 1
            else:
                counts["failed"] += 1

        if self.prune and not counts["failed"]:
            for url in hashes.keys() - articles.keys():
                if self.apply(url, None, lambda: self.store.remove(url)):
                    counts["removed"] += 1
                else:
                    counts["failed"] += 1
        if self.image_limit:
            from image_processing import process_images

            try:
                counts["images"] = process_images(
                    self.store, self.state, articles.values(), self.image_limit,
                )
            except Exception as exc:
                logger.warning("Image ingestion could not run (%s)", type(exc).__name__)
                counts["images"] = {"attempted": 0, "indexed": 0, "failed": 1}
        return counts

    def apply(self, url, digest, operation):
        try:
            retry(operation)
            self.state.checkpoint(self.scope, url, digest)
        except Exception:
            logger.exception("Could not apply article ingestion change")
            return False
        return True
