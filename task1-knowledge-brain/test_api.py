import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from api import Claude, ClaudeAnswer, create_app


class ApiTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        env = patch.dict(os.environ, {
            "LLM_PROVIDER": "retrieval_only", "ANTHROPIC_API_KEY": "",
            "KNOWLEDGE_BRAIN_MAX_DISTANCE": "0.65",
            "KNOWLEDGE_BRAIN_STATE_DB": str(Path(directory) / "state.sqlite3"),
            "KNOWLEDGE_BRAIN_INGESTION_UTC": "",
        })
        env.start()
        self.addCleanup(env.stop)
        self.store = Mock()
        self.store.collection.count.return_value = 1
        self.store.search.return_value = [{
            "title": "Import categories", "source_url": "https://example.com/categories",
            "text": "Upload the categories CSV.", "distance": 0.2,
            "position": 0, "images": ["https://example.com/csv.png"],
        }]

    def client(self, claude=None):
        client = TestClient(create_app(lambda: self.store, claude))
        self.enterContext(client)
        return client

    def test_health_and_retrieval_only(self):
        client = self.client()
        self.assertEqual(client.get("/health").json(), {"status": "ok", "mode": "retrieval_only"})
        response = client.post("/query", json={"question": "  How do I import categories?  "})
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.store.search.assert_called_once_with("How do I import categories?")
        self.assertEqual((result["mode"], result["status"]), ("retrieval_only", "retrieved"))
        self.assertIsNone(result["answer"])
        self.assertEqual(result["citations"][0]["source_url"], "https://example.com/categories")
        self.assertEqual(result["citations"][0]["images"], ["https://example.com/csv.png"])
        self.assertIn("/query", client.get("/openapi.json").json()["paths"])
        self.assertEqual(client.get("/docs").status_code, 200)

    def test_inline_button_names_do_not_become_separate_instructions(self):
        from api import excerpt_text
        self.assertEqual(excerpt_text('Open the\nActions menu and select\nImport.\nClick "\nStart\n" to proceed.'),
                         'Open the Actions menu and select Import.\nClick "Start" to proceed.')

    def test_joined_sentences_in_indexed_prose(self):
        hit = self.store.search.return_value[0]
        quote = "The same process applies to paid membership plans by configuring a sign-up price."
        hit["text"] = "Join the website." + quote + "\nhttps://example.org/help.Plans"
        provider = Mock()
        provider.answer.return_value = ClaudeAnswer(answer=quote, citation_ids=[1])
        client = self.client(provider)
        for retrieve_only in (False, True):
            result = client.post("/query", json={"question": "Paid plans?", "retrieve_only": retrieve_only}).json()
            self.assertEqual(result["status"], "retrieved" if retrieve_only else "answered")
            self.assertEqual(result["citations"][0]["text"],
                             "Join the website. " + quote + "\nhttps://example.org/help.Plans")
        self.assertIn("website.The", hit["text"])
        provider.answer.return_value = ClaudeAnswer(answer="Paid plans are free.", citation_ids=[1])
        self.assertEqual(client.post("/query", json={"question": "Paid plans?"}).json()["status"],
                         "escalation_required")

    def test_steps_are_attributed_to_the_matching_passage(self):
        hit = self.store.search.return_value[0]
        hit["text"] = "1. Open Settings.\nType the text into the\nSearch\nbox."
        self.store.search.return_value.append(hit | {"position": 1, "text": "Click\nSave\nin the bar."})
        provider = Mock()
        provider.answer.return_value = ClaudeAnswer(
            answer="Open Settings.\nType the text into the Search box.\nClick Save in the bar.",
            citation_ids=[2, 1])
        client = self.client(provider)
        result = client.post("/query", json={"question": "How?"}).json()
        self.assertEqual(result["answer"], "1. Open Settings. [1]\n2. Type the text into the Search box. [1]\n3. Click Save in the bar. [2]")
        self.assertEqual(result["answer_citation_ids"], [1, 2])
        provider.answer.return_value.citation_ids = [1]
        self.assertIsNone(client.post("/query", json={"question": "How?"}).json()["answer"])

    def test_invalid_input(self):
        client = self.client()
        for payload in ({}, {"question": " "}, {"question": 42}, {"question": "x" * 2001}):
            self.assertEqual(client.post("/query", json=payload).status_code, 422)
        self.store.search.assert_not_called()

    def test_weak_or_missing_evidence_escalates_before_generation(self):
        claude = Mock()
        client = self.client(claude)
        weak = self.store.search.return_value[0] | {"distance": 0.9}
        for hits in ([weak], []):
            self.store.search.return_value = hits
            result = client.post("/query", json={"question": "Question"}).json()
            self.assertEqual(result["status"], "escalation_required")
            self.assertEqual(result["escalation"]["reason"], "insufficient_evidence")
            self.assertTrue(result["escalation"]["contact_url"])
            self.assertIsNone(result["answer"])
        claude.answer.assert_not_called()

    def test_claude_response_and_invalid_citation(self):
        sdk = Mock()
        create = sdk.messages.create
        create.return_value.content = [Mock(type="text", text='{"answer":"Upload the categories CSV.","citation_ids":[1]}')]
        client = self.client(Claude(sdk, "test-model"))
        result = client.post("/query", json={"question": "Question"}).json()
        self.assertEqual((result["mode"], result["status"]), ("claude", "answered"))
        self.assertEqual(result["answer_citation_ids"], [1])
        self.assertEqual(create.call_args.kwargs["model"], "test-model")
        create.return_value.content[0].text = '{"answer":"Upload a CSV.","citation_ids":[99]}'
        result = client.post("/query", json={"question": "Question"}).json()
        self.assertEqual(result["escalation"]["reason"], "generation_unavailable")
        self.assertIsNone(result["answer"])

    def test_claude_abstention_and_provider_failure(self):
        claude = Mock()
        claude.answer.return_value = ClaudeAnswer(answer=None, citation_ids=[])
        client = self.client(claude)
        result = client.post("/query", json={"question": "Question"}).json()
        self.assertEqual(result["escalation"]["reason"], "insufficient_evidence")
        claude.answer.side_effect = RuntimeError("private upstream detail")
        response = client.post("/query", json={"question": "Question"})
        self.assertEqual(response.json()["escalation"]["reason"], "generation_unavailable")
        self.assertNotIn("private upstream detail", response.text)

    def test_retrieval_failure(self):
        client = self.client()
        self.store.collection.count.side_effect = RuntimeError("private database detail")
        self.store.search.side_effect = RuntimeError("private database detail")
        self.assertEqual(client.get("/health").status_code, 503)
        response = client.post("/query", json={"question": "Question"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": {"code": "retrieval_unavailable"}})
