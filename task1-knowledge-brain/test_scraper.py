import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

import scraper


class ScraperTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.now = 100
        self.requests = []
        self.routes = {}
        self.sleep = patch.object(scraper.asyncio, "sleep", self.advance)
        self.sleep.start()
        self.addCleanup(self.sleep.stop)
        self.monotonic = patch.object(scraper, "time", type(
            "Clock", (), {"monotonic": lambda: self.now}
        ))
        self.monotonic.start()
        self.addCleanup(self.monotonic.stop)
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self.respond))
        self.addAsyncCleanup(self.client.aclose)

    async def advance(self, seconds):
        self.now += seconds

    def respond(self, request):
        self.requests.append((request.url.path, self.now))
        result = self.routes[str(request.url)]
        if isinstance(result, list):
            result = result.pop(0)
        if isinstance(result, (Exception, asyncio.CancelledError)):
            raise result
        return result

    def url(self, slug):
        return str(httpx.URL(scraper.SITEMAP_URL).join(f"/support/solutions/articles/{slug}"))

    def sitemap(self, *urls):
        entries = "".join(f"<url><loc>{url}</loc></url>" for url in urls)
        self.routes[scraper.SITEMAP_URL] = httpx.Response(200, text=f"<urlset>{entries}</urlset>")
        self.routes[str(httpx.URL(scraper.SITEMAP_URL).join("/robots.txt"))] = httpx.Response(
            200, text="User-agent: *\nAllow: /"
        )

    def article(self, url, title="Sample"):
        self.routes[url] = httpx.Response(
            200, text=f'<h1>{title}</h1><div class="article-body">Some text<img src="/picture.png"></div>'
        )

    async def run_crawl(self, limit=None):
        await scraper.crawl(scraper.Crawler(self.client), self.data, limit)

    async def test_limit_resume_and_preserve_existing_fields(self):
        old, first, second = map(self.url, ("old", "first", "second"))
        saved = {"url": old, "title": "Saved", "content": "Saved text", "images": ["old.png"]}
        scraper.save_json(self.data / "articles.json", [saved])
        self.sitemap(old, first, first, second)
        self.article(first)
        self.article(second)
        await self.run_crawl(limit=1)
        articles = json.loads((self.data / "articles.json").read_text())
        self.assertEqual(articles, [saved, {
            "url": first, "title": "Sample", "content": "Some text",
            "images": [str(httpx.URL(first).join("/picture.png"))],
            "image_contexts": {str(httpx.URL(first).join("/picture.png")): "Some text"},
            "image_metadata": {str(httpx.URL(first).join("/picture.png")): {
                "alt": "", "title": "", "width": "", "height": "",
                "class": "", "role": "", "aria-hidden": "",
            }},
        }])
        await self.run_crawl()
        articles = json.loads((self.data / "articles.json").read_text())
        self.assertEqual([item["url"] for item in articles], [old, first, second])
        self.assertEqual(sum(path.endswith("/first") for path, _ in self.requests), 1)
        self.assertFalse(any(path.endswith("/old") for path, _ in self.requests))

    async def test_checkpoint_survives_interruption(self):
        first, second = self.url("first"), self.url("second")
        self.sitemap(first, second)
        self.article(first)
        self.routes[second] = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.run_crawl()
        self.assertEqual(scraper.load_json(self.data / "articles.json", [])[0]["url"], first)

    async def test_sitemap_index(self):
        url = self.url("nested")
        self.sitemap(url)
        nested = str(httpx.URL(scraper.SITEMAP_URL).join("/nested.xml"))
        self.routes[nested] = self.routes[scraper.SITEMAP_URL]
        self.routes[scraper.SITEMAP_URL] = httpx.Response(
            200, text=f'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"<sitemap><loc>{nested}</loc></sitemap></sitemapindex>"
        )
        self.article(url)
        await self.run_crawl()
        self.assertEqual(scraper.load_json(self.data / "articles.json", [])[0]["url"], url)

    async def test_scrape_preserves_image_metadata_and_nearby_text(self):
        url = self.url("image-metadata")
        self.sitemap(url)
        self.routes[url] = httpx.Response(
            200, text='<h1>Import members</h1><div class="article-body">'
            '<p>Open the import screen.</p><img src="/step.png" alt="Import dialog" '
            'width="640" height="480" class="article-screenshot"></div>'
        )
        await self.run_crawl(limit=1)
        article = scraper.load_json(self.data / "articles.json", [])[0]
        image = article["images"][0]
        self.assertEqual(article["image_metadata"][image]["alt"], "Import dialog")
        self.assertEqual(article["image_metadata"][image]["width"], "640")
        self.assertIn("Open the import screen", article["image_contexts"][image])

    async def test_robots_rules_redirect_and_delay(self):
        first, blocked = self.url("first"), self.url("blocked")
        self.sitemap(first)
        self.routes[str(httpx.URL(first).join("/robots.txt"))] = httpx.Response(
            200, text="User-agent: *\nDisallow: /support/solutions/*\n"
            "Allow: /support/solutions/articles/first$\nCrawl-delay: 3\n"
        )
        self.routes[first] = httpx.Response(302, headers={"Location": blocked})
        await self.run_crawl()
        self.assertEqual([t for _, t in self.requests], [100, 103, 106])
        failures = scraper.load_json(self.data / "failed_urls.json", {})
        self.assertIn("Disallowed by robots.txt", failures[first])

    async def test_retries_backoff_and_retry_after(self):
        url = self.url("retry")
        self.sitemap(url)
        self.article(url)
        self.routes[url] = [
            httpx.ConnectError("temporary connection failure"),
            httpx.Response(500),
            httpx.Response(429, headers={"Retry-After": "9"}),
            self.routes[url],
        ]
        await self.run_crawl()
        times = [t for path, t in self.requests if path.endswith("/retry")]
        self.assertEqual([b - a for a, b in zip(times, times[1:])], [2, 4, 9])
        future = datetime.now(timezone.utc) + timedelta(seconds=30)
        self.assertGreater(scraper.retry_after(format_datetime(future)), 28)

    async def test_exhausted_failure_recorded_then_cleared(self):
        url = self.url("retry")
        self.sitemap(url)
        self.routes[url] = httpx.Response(503)
        await self.run_crawl()
        self.assertEqual(sum(path.endswith("/retry") for path, _ in self.requests), 4)
        self.assertIn(url, scraper.load_json(self.data / "failed_urls.json", {}))
        self.article(url)
        await self.run_crawl()
        self.assertEqual(scraper.load_json(self.data / "failed_urls.json", None), {})

    def test_atomic_replace_failure_preserves_checkpoint(self):
        path = self.data / "articles.json"
        scraper.save_json(path, [{"url": "original"}])
        previous = path.read_bytes()
        with patch.object(scraper.os, "replace", side_effect=OSError("replace failed")):
            with self.assertRaises(OSError):
                scraper.save_json(path, [{"url": "new"}])
        self.assertEqual(path.read_bytes(), previous)
        self.assertEqual(list(self.data.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
