import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from api import create_app


class ProviderTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "fake-gemini-key",
            "GEMINI_MODEL": "test-model", "ANTHROPIC_API_KEY": "fake-claude-key",
            "KNOWLEDGE_BRAIN_MAX_DISTANCE": "0.65",
            "KNOWLEDGE_BRAIN_STATE_DB": str(Path(directory) / "state.sqlite3"),
            "KNOWLEDGE_BRAIN_INGESTION_UTC": "",
        }))
        self.store = Mock()
        self.store.collection.count.return_value = 2
        strong = {
            "title": "CSV import", "source_url": "https://example.com/csv",
            "images": [], "position": 0, "text": "Upload a CSV.", "distance": 0.2,
        }
        self.store.search.return_value = [strong, strong | {"distance": 0.9, "text": "Weak evidence"}]
        self.gemini = self.enterContext(patch("google.genai.Client"))
        self.claude = self.enterContext(patch("anthropic.Anthropic"))

    def test_gemini_answer_validation_and_abstention(self):
        generate = self.gemini.return_value.models.generate_content
        with TestClient(create_app(lambda: self.store)) as client:
            self.assertEqual(client.get("/health").json()["mode"], "gemini")
            generate.return_value.text = '{"answer":"Upload a CSV.","citation_ids":[1]}'
            result = client.post("/query", json={"question": "How do I import?"}).json()
            self.assertEqual(result["status"], "answered")
            self.assertEqual(result["answer_citation_ids"], [1])
            self.assertEqual(len(result["citations"]), 2)
            params = generate.call_args.kwargs
            self.assertEqual(params["model"], "test-model")
            self.assertEqual(params["config"]["response_mime_type"], "application/json")
            self.assertEqual([s["id"] for s in json.loads(params["contents"])["sources"]], [1])
            for output, reason in [
                ('{"answer":null,"citation_ids":[]}', "insufficient_evidence"),
                ('{"answer":"Unsupported","citation_ids":[2]}', "generation_unavailable"),
                ('{"answer":"Unsupported","citation_ids":["1"]}', "generation_unavailable"),
                ("malformed", "generation_unavailable"),
            ]:
                generate.return_value.text = output
                result = client.post("/query", json={"question": "Question"}).json()
                self.assertEqual(result["escalation"]["reason"], reason)
                self.assertIsNone(result["answer"])
            self.store.search.return_value = []
            generate.reset_mock()
            result = client.post("/query", json={"question": "Question"}).json()
            self.assertEqual(result["escalation"]["reason"], "insufficient_evidence")
            generate.assert_not_called()
        self.assertEqual(self.gemini.call_args.kwargs["api_key"], "fake-gemini-key")
        self.gemini.return_value.close.assert_called_once()
        self.claude.assert_not_called()

    def test_provider_failure_diagnostics_do_not_log_payload(self):
        error = RuntimeError("private request payload")
        error.code = 429
        error.details = {"error": {"details": [
            {"violations": [{"quotaId": "RequestsPerMinute", "quotaValue": "15",
                             "description": "private request payload"}]}, {"retryDelay": "9s"}]}}
        self.gemini.return_value.models.generate_content.side_effect = error
        with TestClient(create_app(lambda: self.store)) as client, self.assertLogs("api") as logs:
            response = client.post("/query", json={"question": "How?"}).json()
        self.assertEqual(response["escalation"]["reason"], "generation_unavailable")
        self.assertIn("HTTP 429", str(logs.output))
        self.assertIn("quotaId=RequestsPerMinute", str(logs.output))
        self.assertIn("retryDelay=9s", str(logs.output))
        self.assertNotIn("private request payload", str(logs.output))

    def test_multiline_selection_cannot_invent_steps_or_use_weak_sources(self):
        generate = self.gemini.return_value.models.generate_content
        self.store.search.return_value[0]["text"] = "Open Settings.\nClick Save."
        generate.return_value.candidates = []
        with TestClient(create_app(lambda: self.store)) as client:
            for selected, expected in [([1, 2, 2], "1. Open Settings. [1]\n2. Click Save. [1]"),
                                       ([1, 3], None), ([], None)]:
                generate.return_value.text = json.dumps({"line_ids": selected})
                result = client.post("/query", json={"question": "How?"}).json()
                self.assertEqual(result["answer"], expected)
                if expected is None:
                    self.assertEqual(result["escalation"]["reason"], "insufficient_evidence")
                self.assertNotIn("Weak evidence", generate.call_args.kwargs["contents"])
            generate.return_value.candidates = [Mock(finish_reason="MAX_TOKENS")]
            generate.return_value.text = '{"line_ids":[1]}'
            result = client.post("/query", json={"question": "How?"}).json()
            self.assertEqual(result["escalation"]["reason"], "generation_unavailable")

    def test_retrieval_for_downstream_provider(self):
        with TestClient(create_app(lambda: self.store)) as client:
            result = client.post("/query", json={"question": "How?", "retrieve_only": True}).json()
            self.assertEqual(result["status"], "retrieved")
            self.gemini.return_value.models.generate_content.assert_not_called()

    def test_missing_key_and_explicit_retrieval_only(self):
        for provider, key in [("gemini", ""), ("retrieval_only", "unused")]:
            with patch.dict(os.environ, {"LLM_PROVIDER": provider, "GEMINI_API_KEY": key}):
                with TestClient(create_app(lambda: self.store)) as client:
                    result = client.post("/query", json={"question": "Question"}).json()
                    self.assertEqual(result["mode"], "retrieval_only")
                    self.assertIsNone(result["answer"])
        self.gemini.assert_not_called()
        self.claude.assert_not_called()

    def test_default_provider_preserves_claude(self):
        with patch.dict(os.environ, {"LLM_PROVIDER": ""}):
            with TestClient(create_app(lambda: self.store)) as client:
                self.assertEqual(client.get("/health").json()["mode"], "claude")
        self.assertEqual(self.claude.call_args.kwargs["api_key"], "fake-claude-key")
        self.gemini.assert_not_called()
