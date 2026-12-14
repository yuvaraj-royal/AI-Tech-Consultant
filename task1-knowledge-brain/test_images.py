from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import httpx
from PIL import Image

from api import Citation
from image_processing import ImageProcessor, Settings, Vision, download, pinned_address
from ingestion import Ingestion
from state import State
from test_knowledge_brain import TestEmbedder
from vector_store import VectorStore


URL = "https://s3.amazonaws.com/cdn.freshdesk.com/example.png"
DESCRIPTION = '{"visible_text":["categories"],"ui_elements":["Import"],"settings":[],"steps":[]}'
BATCH_DESCRIPTION = '{"images":[{"index":0,"visible_text":["categories"],"ui_elements":["Import"],"settings":[],"steps":[]}]}'


def png(width=64, height=64, color=(1, 2, 3)):
    buffer = BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


class ImageTests(unittest.TestCase):
    def test_download_pins_tls_and_checks_limits(self):
        def respond(request):
            self.assertEqual(request.url.host, "8.8.8.8")
            self.assertEqual(request.headers["Host"], "s3.amazonaws.com")
            self.assertEqual(request.extensions["sni_hostname"], "s3.amazonaws.com")
            return httpx.Response(200, headers={"Content-Type": "image/png"},
                                  stream=httpx.ByteStream(png()))

        with patch("image_processing.pinned_address", return_value="8.8.8.8") as resolve:
            with httpx.Client(transport=httpx.MockTransport(respond)) as client:
                for url in (
                    "https://127.0.0.1/image.png", URL.replace("https:", "http:"),
                    URL.replace("cdn.freshdesk.com", "other-bucket"),
                    URL.replace("s3.amazonaws.com", "s3.amazonaws.com:444"),
                ):
                    with self.assertRaises(ValueError):
                        download(client, url, 1000, 3)
                resolve.assert_not_called()
                self.assertEqual(download(client, URL, 1000, 3), (png(), "image/png"))
                with self.assertRaisesRegex(ValueError, "download budget"):
                    download(client, URL, 10, 3)

    def test_private_resolution_and_redirect_are_rejected(self):
        with patch("image_processing.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("10.0.0.2", 443))]):
            with self.assertRaises(ValueError):
                pinned_address("s3.amazonaws.com")
        response = Mock(return_value=httpx.Response(302, headers={"Location": "https://127.0.0.1/"}))
        with patch("image_processing.pinned_address", return_value="8.8.8.8"):
            with httpx.Client(transport=httpx.MockTransport(response), follow_redirects=False) as client:
                with self.assertRaises(httpx.HTTPStatusError):
                    download(client, URL, 1000, 3)
        response.assert_called_once()

    def test_cache_limit_index_and_text_reindex(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        state = State(root / "state.sqlite3")
        store = VectorStore(root / "chroma", TestEmbedder())
        self.addCleanup(store.client.close)
        sdk = Mock()
        sdk.models.generate_content.return_value.text = BATCH_DESCRIPTION
        processor = ImageProcessor(store, state, Vision("gemini", "test", sdk), Mock(),
                                   Settings(0, 3, 1000, 2, daily_request_budget=10))
        processor.fetch = Mock(return_value=(png(), "image/png"))
        articles = [{
            "url": f"https://support.brilliantdirectories.com/{i}", "title": f"Guide {i}",
            "content": "Written instructions.", "images": [URL],
            "image_contexts": {URL: f"Screenshot context {i}"},
        } for i in range(2)]
        first = processor.process(articles, 1)
        self.assertEqual(first["indexed"], 2)
        self.assertEqual(first["duplicate_sources"], 1)
        self.assertEqual(processor.process(articles, 1)["indexed"], 0)
        self.assertEqual(processor.process(articles, 1)["considered"], 0)
        sdk.models.generate_content.assert_called_once()
        store.index(articles)
        self.assertEqual(store.collection.count(), 4)
        hits = [Citation(id=i, **hit) for i, hit in enumerate(store.search("categories"), 1)]
        self.assertEqual(hits[0].kind, "image")
        self.assertEqual(hits[0].image_url, URL)
        self.assertTrue(hits[0].article_context.startswith("Screenshot context "))
        self.assertEqual(hits[0].image_context_kind, "nearby")
        self.assertIn(hits[0].source_url, {article["url"] for article in articles})

    def test_gemini_batches_distinct_hashes_and_preserves_each_source_mapping(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        state = State(root / "state.sqlite3")
        done, mappings = set(), []
        store = Mock()
        store.image_ids.side_effect = lambda: set(done)
        def index(image_id, article, url, position, context, text):
            done.add(image_id)
            mappings.append((article["url"], text))
        store.index_image.side_effect = index
        sdk = Mock()
        sdk.models.generate_content.return_value.text = json.dumps({"images": [
            {"index": 1, "visible_text": ["Second"], "ui_elements": [], "settings": [], "steps": []},
            {"index": 0, "visible_text": ["First"], "ui_elements": [], "settings": [], "steps": []},
        ]})
        processor = ImageProcessor(
            store, state, Vision("gemini", "test", sdk), Mock(),
            Settings(0, 3, 1000, 1, daily_request_budget=1, batch_size=2),
        )
        url2 = URL.replace("example.png", "second.png")
        processor.fetch = Mock(side_effect=[(png(color=(1, 2, 3)), "image/png"),
                                           (png(color=(4, 5, 6)), "image/png")])
        articles = [{"url": f"https://support.brilliantdirectories.com/guide-{i}",
                     "title": "Import settings", "content": "Click the Import button to open settings.",
                     "images": [url], "image_contexts": {url: f"Guide step {i}"}}
                    for i, url in enumerate((URL, url2))]
        result = processor.process(articles, 2)
        self.assertEqual((result["unique_content"], result["api_requests"], result["indexed"]), (2, 1, 2))
        self.assertEqual(result["daily_requests_used"], 1)
        self.assertEqual(sdk.models.generate_content.call_count, 1)
        contents = sdk.models.generate_content.call_args.kwargs["contents"]
        self.assertEqual(sum(type(part).__name__ == "Part" for part in contents), 2)
        self.assertEqual(dict(mappings), {articles[0]["url"]: "visible_text: First",
                                         articles[1]["url"]: "visible_text: Second"})

    def test_same_content_hash_uses_one_description_for_distinct_sources(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        state = State(root / "state.sqlite3")
        store = Mock()
        store.image_ids.return_value = set()
        sdk = Mock()
        sdk.models.generate_content.return_value.text = json.dumps({"images": [
            {"index": 0, "visible_text": ["Shared controls"], "ui_elements": [], "settings": [], "steps": []}
        ]})
        processor = ImageProcessor(
            store, state, Vision("gemini", "test", sdk), Mock(),
            Settings(0, 3, 1000, 1, daily_request_budget=1, batch_size=4),
        )
        url2 = URL.replace("example.png", "copy.png")
        processor.fetch = Mock(return_value=(png(), "image/png"))
        articles = [{"url": f"https://support.brilliantdirectories.com/copy-{i}",
                     "title": "Category import", "content": "Select the import tab and upload a file.",
                     "images": [url], "image_contexts": {url: f"Step {i}"}}
                    for i, url in enumerate((URL, url2))]
        result = processor.process(articles, 2)
        self.assertEqual(result["unique_content"], 1)
        self.assertEqual(result["duplicate_sources"], 1)
        self.assertEqual(result["indexed"], 2)
        self.assertEqual(sdk.models.generate_content.call_count, 1)
        self.assertEqual(store.index_image.call_count, 2)
        self.assertEqual(state.image_requests_used(), 1)

    def test_content_hash_cache_survives_restart_and_maps_to_later_source(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        state = State(root / "state.sqlite3")
        done, mappings = set(), []
        store = Mock()
        store.image_ids.side_effect = lambda: set(done)
        def index(image_id, article, url, position, context, text):
            done.add(image_id)
            mappings.append((article["url"], text))
        store.index_image.side_effect = index
        sdk = Mock()
        sdk.models.generate_content.return_value.text = BATCH_DESCRIPTION
        vision = Vision("gemini", "test", sdk)
        first = {"url": "https://support.brilliantdirectories.com/first-guide",
                 "title": "Import members", "content": "Click Import to open settings.",
                 "images": [URL]}
        second = {**first, "url": "https://support.brilliantdirectories.com/second-guide"}
        settings = Settings(0, 3, 1000, 1, daily_request_budget=1, batch_size=2)
        processor = ImageProcessor(store, state, vision, Mock(), settings)
        processor.fetch = Mock(return_value=(png(), "image/png"))
        self.assertEqual(processor.process([first], 1)["api_requests"], 1)

        resumed = ImageProcessor(store, state, vision, Mock(), settings)
        resumed.fetch = Mock(return_value=(png(), "image/png"))
        result = resumed.process([second], 1)
        self.assertEqual((result["cache_hits"], result["api_requests"], result["indexed"]), (1, 0, 1))
        self.assertEqual(sdk.models.generate_content.call_count, 1)
        self.assertEqual(mappings[-1], (second["url"], "visible_text: categories\nui_elements: Import"))

    def test_instructional_priority_selects_high_value_image_first(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        state = State(root / "state.sqlite3")
        store, sdk = Mock(), Mock()
        store.image_ids.return_value = set()
        sdk.models.generate_content.return_value.text = BATCH_DESCRIPTION
        processor = ImageProcessor(store, state, Vision("gemini", "test", sdk), Mock(),
                                   Settings(0, 3, 1000, 1, daily_request_budget=1, batch_size=4))
        low = URL.replace("example.png", "low.png")
        high = URL.replace("example.png", "high.png")
        processor.fetch = Mock(side_effect=[(png(color=(1, 2, 3)), "image/png")])
        articles = [
            {"url": "https://support.brilliantdirectories.com/a", "title": "Guide",
             "content": "Open the admin portal.", "images": [low]},
            {"url": "https://support.brilliantdirectories.com/b", "title": "Import members",
             "content": "Click the Upload button, select a CSV file, and save the settings.",
             "images": [high]},
        ]
        result = processor.process(articles, 1)
        self.assertEqual(result["considered"], 1)
        self.assertEqual(processor.fetch.call_args.args[0], high)
        self.assertEqual(result["indexed"], 1)

    def test_request_budget_pauses_and_resumes_without_marking_pending_images_done(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        state = State(root / "state.sqlite3")
        done, mappings = set(), []
        store = Mock()
        store.image_ids.side_effect = lambda: set(done)
        def index(image_id, *args):
            done.add(image_id)
            mappings.append(image_id)
        store.index_image.side_effect = index
        sdk = Mock()
        sdk.models.generate_content.return_value.text = json.dumps({"images": [
            {"index": 0, "visible_text": ["Step"], "ui_elements": [], "settings": [], "steps": []}
        ]})
        vision = Vision("gemini", "test", sdk)
        articles = [{"url": f"https://support.brilliantdirectories.com/resume-{i}",
                     "title": "Upload member records", "content": "Click upload to select a CSV.",
                     "images": [url], "image_contexts": {url: "Upload instructions"}}
                    for i, url in enumerate((URL, URL.replace("example.png", "other.png")))]
        fetched = [(png(color=(1, 2, 3)), "image/png"), (png(color=(8, 9, 10)), "image/png"),
                   (png(color=(8, 9, 10)), "image/png")]
        settings = Settings(0, 3, 1000, 1, daily_request_budget=1, batch_size=1)
        first = ImageProcessor(store, state, vision, Mock(), settings)
        first.fetch = Mock(side_effect=fetched[:2])
        paused = first.process(articles, 2)
        self.assertTrue(paused["budget_exhausted"])
        self.assertEqual((paused["indexed"], paused["daily_requests_used"]), (1, 1))
        self.assertEqual(len(done), 1)

        resumed = ImageProcessor(store, state, vision, Mock(),
                                 Settings(0, 3, 1000, 1, daily_request_budget=2, batch_size=1))
        resumed.fetch = Mock(side_effect=fetched[2:])
        completed = resumed.process(articles, 2)
        self.assertFalse(completed["budget_exhausted"])
        self.assertEqual((completed["indexed"], completed["daily_requests_used"]), (1, 2))
        self.assertEqual(len(done), 2)

    def test_decorative_irrelevant_and_tracking_images_are_filtered(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        state = State(root / "state.sqlite3")
        store, sdk = Mock(), Mock()
        store.image_ids.return_value = set()
        processor = ImageProcessor(store, state, Vision("gemini", "test", sdk), Mock(),
                                   Settings(0, 3, 1000, 1, daily_request_budget=5))
        fetched = []
        processor.fetch = Mock(side_effect=lambda url: fetched.append(url) or (
            (png(1, 1), "image/png") if url.endswith("tiny.png") else (png(), "image/png")))
        urls = [URL.replace("example.png", "logo.png"),
                URL.replace("example.png", "tiny.png"),
                URL.replace("example.png", "photo.png")]
        articles = [
            {"url": "https://support.brilliantdirectories.com/a", "title": "Settings guide",
             "content": "Click the Settings button to open the screen.", "images": [urls[0]]},
            {"url": "https://support.brilliantdirectories.com/b", "title": "Settings guide",
             "content": "Click the Settings button to open the screen.", "images": [urls[1]]},
            {"url": "https://support.brilliantdirectories.com/c", "title": "Welcome",
             "content": "A general introduction to our organization.", "images": [urls[2]]},
        ]
        result = processor.process(articles, 5)
        self.assertEqual(result["filtered"], 3)
        self.assertEqual(result["considered"], 1)
        self.assertEqual(fetched, [urls[1]])
        sdk.models.generate_content.assert_not_called()
        self.assertEqual(len(state.filtered_image_ids()), 3)

    def test_sqlite_daily_budget_resets_by_utc_date_and_is_hard_capped(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        state = State(root / "state.sqlite3")
        self.assertTrue(state.reserve_image_request(1, "2026-12-14"))
        self.assertFalse(state.reserve_image_request(1, "2026-12-14"))
        self.assertEqual(state.image_requests_used("2026-12-14"), 1)
        self.assertTrue(state.reserve_image_request(1, "2026-12-15"))

    def test_provider_retries_consume_the_same_hard_daily_budget(self):
        class QuotaError(Exception):
            status_code = 429
        root = Path(self.enterContext(TemporaryDirectory()))
        state = State(root / "state.sqlite3")
        store, sdk = Mock(), Mock()
        store.image_ids.return_value = set()
        sdk.models.generate_content.side_effect = QuotaError("quota exceeded")
        processor = ImageProcessor(
            store, state, Vision("gemini", "test", sdk), Mock(),
            Settings(0, 3, 1000, 3, daily_request_budget=1, batch_size=1),
        )
        processor.fetch = Mock(return_value=(png(), "image/png"))
        article = {"url": "https://support.brilliantdirectories.com/retry",
                   "title": "Import screen", "content": "Click the Import button.",
                   "images": [URL]}
        with patch("image_processing.time.sleep"):
            result = processor.process([article], 1)
        self.assertTrue(result["budget_exhausted"])
        self.assertEqual((result["api_requests"], result["daily_requests_used"]), (1, 1))
        self.assertEqual(result["indexed"], 0)
        self.assertEqual(store.index_image.call_count, 0)

    def test_claude_vision_and_transient_failure(self):
        sdk = Mock()
        sdk.messages.create.return_value.content = [Mock(type="text", text=DESCRIPTION)]
        state, store = Mock(), Mock()
        state.image_description.return_value = None
        state.empty_image_ids.return_value = set()
        state.filtered_image_reasons.return_value = {}
        state.reserve_image_request.return_value = True
        state.image_requests_used.side_effect = [0, 1, 1, 2]
        store.image_ids.return_value = set()
        processor = ImageProcessor(store, state, Vision("claude", "test", sdk), Mock(),
                                   Settings(0, 3, 1000, 2, daily_request_budget=10))
        processor.fetch = Mock(side_effect=[httpx.ReadTimeout("timeout"), (png(), "image/png")])
        articles = [{"url": "https://support.brilliantdirectories.com/article", "title": "Guide",
                     "content": "Click the settings button to open the screen.",
                     "images": [URL], "image_contexts": {URL: "Settings screenshot"}}]
        with patch("image_processing.time.sleep"):
            result = processor.process(articles, 1)
        self.assertEqual((result["indexed"], result["api_requests"], result["failed"]), (1, 1, 0))
        self.assertEqual(processor.fetch.call_count, 2)
        image = sdk.messages.create.call_args.kwargs["messages"][0]["content"][0]["source"]
        self.assertEqual(image["media_type"], "image/png")
        sdk.messages.create.return_value.content[0].text = "invalid output"
        with self.assertLogs("image_processing", level="WARNING"):
            self.assertEqual(processor.process([{**articles[0], "images": [URL + "?second"]}], 1)["failed"], 1)

    def test_image_ingestion_is_opt_in_and_resumes_after_text_checkpoint(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        source = root / "articles.json"
        source.write_text(json.dumps([{
            "url": "https://example.com/article", "title": "Guide", "content": "Text",
            "images": [URL], "image_contexts": {URL: "Nearby"},
        }]), encoding="utf-8")
        state, store = State(root / "state.sqlite3"), Mock()
        with patch("image_processing.process_images", return_value={"indexed": 1}) as process:
            with patch.dict(os.environ, {"IMAGE_INGESTION_LIMIT": "0"}):
                self.assertEqual(Ingestion(store, state, source, root).ingest()["indexed"], 1)
            process.assert_not_called()
            with patch.dict(os.environ, {"IMAGE_INGESTION_LIMIT": "5"}):
                result = Ingestion(store, state, source, root).ingest()
            self.assertEqual(result["unchanged"], 1)
            self.assertEqual(result["images"]["indexed"], 1)
            self.assertEqual(process.call_args.args[3], 5)
            self.assertEqual(list(process.call_args.args[2])[0]["image_contexts"][URL], "Nearby")
            store.index.assert_called_once()
