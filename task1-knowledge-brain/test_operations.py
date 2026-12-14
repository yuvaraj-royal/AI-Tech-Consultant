import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from api import ClaudeAnswer, create_app
from ingestion import Ingestion
from state import State
from test_knowledge_brain import TestEmbedder
from vector_store import VectorStore


def article(url, content):
    return {"url": url, "title": "Example", "content": content, "images": []}


class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.root / "articles.json"
        self.database = self.root / "state.sqlite3"
        self.enterContext(patch.dict(os.environ, {
            "LLM_PROVIDER": "retrieval_only",
            "KNOWLEDGE_BRAIN_STATE_DB": str(self.database),
            "KNOWLEDGE_BRAIN_ARTICLES": str(self.source),
            "KNOWLEDGE_BRAIN_STORE": str(self.root),
            "KNOWLEDGE_BRAIN_INGESTION_UTC": "",
            "KNOWLEDGE_BRAIN_INGESTION_PRUNE": "0",
            "KNOWLEDGE_BRAIN_WEBSITE_LIMIT": "0",
        }))

    def save(self, articles):
        self.source.write_text(json.dumps(articles), encoding="utf-8")

    def test_escalation_persists_and_resolution_is_idempotent(self):
        store = Mock()
        store.search.return_value = []
        with TestClient(create_app(lambda: store)) as client:
            result = client.post("/query", json={"question": "Unknown"}).json()
            self.assertIsNone(result["answer"])
            record_id = result["escalation"]["id"]
            manual = client.post("/escalations", json={"question": "Need help"})
            self.assertEqual(manual.status_code, 201)
            self.assertEqual(manual.json()["reason"], "human_requested")
            self.assertEqual(client.post("/escalations", json={"question": " "}).status_code, 422)
        with TestClient(create_app(lambda: store)) as client:
            records = client.get("/escalations?status=open").json()
            self.assertEqual(len(records), 2)
            self.assertTrue(records[1]["timestamp"])
            self.assertEqual(records[1]["reason"], "insufficient_evidence")
            self.assertEqual(records[1]["evidence"], [])
            url = f"/escalations/{record_id}/resolve"
            self.assertEqual(client.post(url, json={"resolution": " "}).status_code, 422)
            self.assertEqual(client.post(url, json={"resolution": "Handled"}).json()["status"], "resolved")
            repeated = client.post(url, json={"resolution": "Overwrite"}).json()
            self.assertEqual(repeated["resolution"], "Handled")
            self.assertEqual(client.get("/escalations?status=resolved").json()[0]["id"], record_id)
            self.assertEqual(client.post("/escalations/999/resolve",
                                         json={"resolution": "Handled"}).status_code, 404)

    def test_supported_citation_cannot_pass_unquoted_answer(self):
        store = Mock()
        store.search.return_value = [{
            "title": "Import", "source_url": "https://example.com/a", "images": [],
            "text": "Do not delete the file.", "distance": 0.1, "position": 0,
        }]
        claude = Mock()
        claude.answer.return_value = ClaudeAnswer(answer="Delete the file.", citation_ids=[1])
        with TestClient(create_app(lambda: store, claude)) as client:
            result = client.post("/query", json={"question": "What should I do?"}).json()
            self.assertEqual(result["status"], "escalation_required")
            self.assertIsNone(result["answer"])
            saved = client.get("/escalations").json()[0]
            self.assertEqual(saved["evidence"][0]["text"], "Do not delete the file.")

    def test_ingestion_replaces_stale_chunks_prunes_and_persists_checkpoint(self):
        store = VectorStore(self.root / "test-chroma", TestEmbedder())
        self.addCleanup(store.client.close)
        path = self.root / "test-chroma"
        self.save([article("a", "Old categories text."), article("b", "Removed text.")])
        self.assertEqual(Ingestion(store, State(self.database), self.source, path).ingest()["indexed"], 2)
        self.save([article("a", "New categories text.")])
        job = Ingestion(store, State(self.database), self.source, path, prune=True)
        self.assertEqual(job.ingest(), {"indexed": 1, "unchanged": 0, "removed": 1, "failed": 0})
        self.assertEqual(store.collection.count(), 1)
        self.assertEqual(store.search("categories")[0]["text"], "New categories text.")
        with patch.object(store, "index", wraps=store.index) as index:
            self.assertEqual(job.ingest()["unchanged"], 1)
            index.assert_not_called()

    def test_manual_job_prevents_overlap_and_reports_failures(self):
        self.save([article("a", "Example"), article("b", "Other")])
        started = threading.Event()
        release = threading.Event()
        store = Mock()

        def index(articles):
            if articles[0]["url"] == "a":
                started.set()
                if not release.wait(5):
                    raise RuntimeError("Test timeout")
            else:
                raise RuntimeError("Unavailable")

        store.index.side_effect = index
        with patch("ingestion.sleep"), TestClient(create_app(lambda: store)) as client:
            self.assertEqual(client.get("/ingestion/status").json()["status"], "idle")
            self.assertEqual(client.post("/ingestion/run").status_code, 202)
            try:
                self.assertTrue(started.wait(3))
                self.assertEqual(client.post("/ingestion/run").status_code, 409)
                with TestClient(create_app(lambda: store)) as other:
                    self.assertEqual(other.post("/ingestion/run").status_code, 409)
            finally:
                release.set()
            status = self.wait_for_job(client)
            self.assertEqual((status["status"], status["indexed"], status["failed"]), ("partial_failure", 1, 1))
            self.assertEqual(store.index.call_count, 4)
            store.index.reset_mock(side_effect=True)
            self.assertEqual(client.post("/ingestion/run").status_code, 202)
            status = self.wait_for_job(client)
            self.assertEqual((status["status"], status["unchanged"], status["indexed"]), ("succeeded", 1, 1))
            store.index.assert_called_once_with([article("b", "Other")])

    def test_schedule_and_invalid_snapshot(self):
        self.save([])
        store = Mock()
        with patch.dict(os.environ, {"KNOWLEDGE_BRAIN_INGESTION_UTC": "02:00",
                                     "KNOWLEDGE_BRAIN_INGESTION_PRUNE": "1"}):
            with TestClient(create_app(lambda: store)) as client:
                self.assertTrue(client.get("/ingestion/status").json()["next_run_at"])
                self.assertEqual(client.post("/ingestion/run").status_code, 202)
                self.assertEqual(self.wait_for_job(client)["status"], "failed")
                store.index.assert_not_called()
                store.remove.assert_not_called()

    def wait_for_job(self, client):
        for _ in range(100):
            status = client.get("/ingestion/status").json()
            if status["status"] != "running":
                return status
            time.sleep(0.02)
        self.fail("Ingestion did not finish")
