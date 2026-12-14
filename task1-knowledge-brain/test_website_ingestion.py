import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
import httpx

from api import create_app
from ingestion import Ingestion
from scraper import Crawler, SITEMAP_URL
from state import State
from website_ingestion import HOST, refresh


def url(slug):
    return f"https://{HOST}/support/solutions/articles/{slug}"


def article(location, text):
    return {"url": location, "title": "Guide", "content": text, "images": []}


class WebsiteIngestionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.root / "articles.json"
        self.state = State(self.root / "state.sqlite3")
        self.store = Mock()
        self.old = url("100-original-slug")
        self.alias = url("100-updated-slug")
        self.new = url("200-new")
        self.source.write_text(json.dumps([article(self.old, "Original")]), encoding="utf-8")
        self.requests = []
        self.entries = {self.alias: "2026-12-01", self.new: "2026-12-11"}
        self.pages = {self.alias: "Updated", self.new: "New instructions"}
        self.enterContext(patch("scraper.MIN_DELAY", 0))
        self.enterContext(patch.dict(os.environ, {"IMAGE_INGESTION_LIMIT": "0"}))
        self.enterContext(patch("ingestion.refresh_website", side_effect=self.mock_refresh))

    def respond(self, request):
        address = str(request.url)
        self.requests.append(address)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        if address == SITEMAP_URL:
            return httpx.Response(200, text=f"<sitemapindex><sitemap><loc>https://{HOST}/nested.xml</loc></sitemap></sitemapindex>")
        if request.url.path == "/nested.xml":
            xml = "".join(
                f"<url><loc>{location}</loc><lastmod>{stamp}</lastmod></url>"
                for location, stamp in self.entries.items()
            )
            return httpx.Response(200, text=f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{xml}</urlset>')
        page = self.pages[address]
        if isinstance(page, httpx.Response):
            return page
        return httpx.Response(200, text=f'<h1>Guide</h1><div class="article-body">{page}</div>')

    async def mock_refresh(self, state, scope, articles, limit):
        async with httpx.AsyncClient(transport=httpx.MockTransport(self.respond)) as client:
            return await refresh(Crawler(client, host=HOST), state, scope, articles, limit)

    def job(self, limit=1):
        return Ingestion(self.store, self.state, self.source, self.root, website_limit=limit)

    def test_new_updated_and_unchanged_articles_across_runs(self):
        original = self.source.read_bytes()
        first = self.job().ingest()
        self.assertEqual((first["website"]["fetched"], first["website"]["changed"]), (1, 1))
        self.assertNotIn(self.alias, self.requests)
        self.store.index.reset_mock()
        second = self.job().ingest()
        self.assertEqual(second["indexed"], 1)
        self.store.index.assert_called_once_with([article(self.old, "Updated")])
        self.assertEqual(self.source.read_bytes(), original)

        self.store.index.reset_mock()
        self.requests.clear()
        unchanged = self.job().ingest()
        self.assertEqual(unchanged["website"]["fetched"], 0)
        self.assertEqual(unchanged["unchanged"], 2)
        self.store.index.assert_not_called()

        self.entries[self.alias] = "2026-12-12"
        same_content = self.job().ingest()
        self.assertEqual(same_content["website"]["fetched"], 1)
        self.assertEqual(same_content["website"]["changed"], 0)
        self.store.index.assert_not_called()

    def test_retries_resume_indexing_and_preserve_website_failure(self):
        self.pages[self.new] = httpx.Response(503)
        job = self.job(2)
        first = job.ingest()
        self.assertEqual(first["website"]["failed"], 1)
        self.assertEqual(self.requests.count(self.new), 4)
        self.assertEqual(self.state.website_articles(job.scope)[self.new]["error"], "HTTPStatusError")
        self.requests.clear()
        next_run = self.job(2).ingest()
        self.assertEqual(next_run["website"]["fetched"], 0)
        self.assertNotIn(self.new, self.requests)
        self.assertEqual(next_run["unchanged"], 1)

        self.entries[self.alias] = "2026-12-12"
        self.pages[self.alias] = "New revision"
        self.store.index.side_effect = RuntimeError("embedding failed")
        with patch("ingestion.sleep"):
            self.assertEqual(self.job().ingest()["failed"], 1)
        self.requests.clear()
        self.store.index.reset_mock(side_effect=True)
        recovered = self.job().ingest()
        self.assertEqual(recovered["indexed"], 1)
        self.assertNotIn(self.alias, self.requests)
        self.store.index.assert_called_once_with([article(self.old, "New revision")])

    def test_manual_endpoint_reports_and_persists_website_summary(self):
        env = {
            "LLM_PROVIDER": "retrieval_only", "KNOWLEDGE_BRAIN_STATE_DB": str(self.state.path),
            "KNOWLEDGE_BRAIN_ARTICLES": str(self.source), "KNOWLEDGE_BRAIN_STORE": str(self.root),
            "KNOWLEDGE_BRAIN_INGESTION_UTC": "02:00", "KNOWLEDGE_BRAIN_WEBSITE_LIMIT": "1",
        }
        with patch.dict(os.environ, env):
            with TestClient(create_app(lambda: self.store)) as client:
                self.assertEqual(client.post("/ingestion/run").status_code, 202)
                for _ in range(100):
                    result = client.get("/ingestion/status").json()
                    if result["status"] != "running":
                        break
                    time.sleep(0.02)
                self.assertEqual(result["status"], "succeeded")
                self.assertEqual(result["website"]["fetched"], 1)
                self.assertTrue(result["next_run_at"])
            with TestClient(create_app(lambda: self.store)) as client:
                self.assertEqual(client.get("/ingestion/status").json()["website"], result["website"])
