from contextlib import nullcontext
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
import httpx

from api import create_app
from workflow import Provider, Quote


EVIDENCE = {
    "id": 1, "title": "Import categories", "source_url": "https://example.org/categories",
    "text": "Upload a CSV in the category import screen.", "distance": 0.2,
}
PAYLOAD = {"status": "retrieved", "citations": [EVIDENCE]}
EMAIL = {
    "sender": "case@example.org", "subject": "Import categories",
    "body": "Can I upload my categories from a CSV file?",
}


class InboxTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "TASK1_URL": "http://127.0.0.1:8000", "INBOX_MAX_DISTANCE": "0.65",
        }))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "inbox.sqlite3"
        self.knowledge = Mock(return_value=httpx.Response(200, json=PAYLOAD))
        self.provider = Mock()
        self.provider.select.return_value = [Quote(citation_id=1, text=EVIDENCE["text"])]

    def client(self, provider=True, seed=False):
        return self.enterContext(TestClient(create_app(
            db_path=self.path, seed=seed, transport=httpx.MockTransport(self.knowledge),
            provider_factory=lambda: nullcontext(self.provider if provider else None),
        )))

    def add(self, client, **overrides):
        response = client.post("/inbox", json=EMAIL | overrides)
        self.assertEqual(response.status_code, 201)
        return f'/inbox/{response.json()["id"]}'

    def test_seed_is_realistic_unique_and_idempotent(self):
        for _ in range(2):
            with TestClient(create_app(db_path=self.path, seed=True,
                                       provider_factory=lambda: nullcontext())) as client:
                rows = client.get("/inbox?limit=100").json()
                self.assertEqual(len(rows), 52)
                self.assertEqual(len({row["body"] for row in rows}), 52)
                self.assertTrue(all(row["sender"].endswith(".example") for row in rows))

    def test_grounded_draft_review_versions_and_simulated_send(self):
        client = self.client()
        path = self.add(client)
        classification = client.post(path + "/classify").json()["classification"]
        self.assertEqual(classification, {"category": "members", "urgency": "normal", "risk": "low", "flags": []})
        generated = client.post(path + "/drafts").json()["draft"]
        self.assertEqual(generated["version"], 1)
        self.assertEqual(generated["citations"][0]["id"], 1)
        self.assertIn(EVIDENCE["text"], generated["body"])
        request = self.knowledge.call_args.args[0]
        self.assertEqual((request.url.host, request.url.port, request.url.path), ("127.0.0.1", 8000, "/query"))
        self.assertNotIn(EMAIL["sender"], request.content.decode())
        self.assertTrue(json.loads(request.content)["retrieve_only"])
        self.assertEqual(client.post(path + "/simulate-send", json={"version": 1}).status_code, 409)
        updated = client.post(path + "/review", json={
            "action": "edit", "version": 1, "body": "Edited reply", "feedback": "Clarified greeting",
        }).json()
        self.assertEqual(updated["draft_version"], 2)
        self.assertEqual(client.post(path + "/review", json={"action": "approve", "version": 1}).status_code, 409)
        decision = client.post(path + "/review", json={
            "action": "approve", "version": 2, "feedback": "Checked carefully",
        }).json()
        self.assertEqual(decision["status"], "approved")
        for _ in range(2):
            self.assertEqual(client.post(path + "/simulate-send", json={"version": 2}).json()["status"],
                             "simulated_sent")
        detail = client.get(path).json()
        self.assertEqual(detail["body"], EMAIL["body"])
        self.assertEqual([draft["kind"] for draft in detail["drafts"]], ["grounded", "manual"])
        self.assertEqual([review["feedback"] for review in detail["reviews"]],
                         ["Clarified greeting", "Checked carefully"])
        self.assertEqual(client.post(path + "/review", json={"action": "reject", "version": 2}).status_code, 409)

    def test_high_risk_acknowledgment_never_calls_models_and_can_be_rejected(self):
        client = self.client()
        path = self.add(client, subject="Urgent privacy complaint",
                        body="My lawyer is reviewing a breach. I want a refund. This is unacceptable.")
        result = client.post(path + "/drafts").json()
        self.assertEqual(result["reason"], "high_risk")
        self.assertEqual(result["draft"]["kind"], "acknowledgment")
        self.assertEqual(result["draft"]["citations"], [])
        details = client.get(path).json()
        self.assertEqual(details["classification"]["risk"], "high")
        self.assertEqual(set(details["classification"]["flags"]), {"refund", "legal", "security", "complaint"})
        self.knowledge.assert_not_called()
        self.provider.select.assert_not_called()
        result = client.post(path + "/review", json={
            "action": "reject", "version": 1, "feedback": "Route to compliance",
        }).json()
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(client.post(path + "/simulate-send", json={"version": 1}).status_code, 409)

    def test_invalid_evidence_blocks_approval_of_older_draft(self):
        client = self.client()
        path = self.add(client)
        self.assertEqual(client.post(path + "/drafts").json()["draft"]["version"], 1)
        self.provider.select.return_value = [Quote(citation_id=1, text="We reset your account.")]
        result = client.post(path + "/drafts").json()
        self.assertIsNone(result["draft"])
        self.assertEqual(result["reason"], "insufficient_evidence")
        self.assertEqual(client.post(path + "/review", json={"action": "approve", "version": 1}).status_code, 409)
        self.assertEqual(client.get(path).json()["drafts"][0]["version"], 1)

    def test_failed_generation_can_retry_and_requires_review(self):
        client = self.client()
        path = self.add(client)
        good = self.provider.select.return_value
        self.provider.select.return_value = []
        self.assertEqual(client.post(path + "/drafts").json()["reason"], "insufficient_evidence")
        self.assertTrue(client.get(path).json()["approval_blocked"])
        self.provider.select.return_value = good
        result = client.post(path + "/drafts").json()
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["draft"]["version"], 1)
        self.assertFalse(client.get(path).json()["approval_blocked"])
        self.assertEqual(client.post(path + "/simulate-send", json={"version": 1}).status_code, 409)

    def test_numbered_steps_must_match_their_specific_citations(self):
        client = self.client(provider=False)
        path = self.add(client)
        payload = dict(status="answered", answer_citation_ids=[1, 2],
                       citations=[EVIDENCE, EVIDENCE | {"id": 2, "text": "Save changes."}])
        for i, expected in [(2, True), (1, False)]:
            payload["answer"] = f"1. {EVIDENCE['text']} [1]\n2. Save changes. [{i}]"
            self.knowledge.return_value = httpx.Response(200, json=payload)
            self.assertEqual(bool(client.post(path + "/drafts").json()["draft"]), expected)

    def test_task1_rate_limit_and_failures(self):
        client = self.client()
        path = self.add(client)
        self.knowledge.return_value = httpx.Response(429, headers={"Retry-After": "12"})
        response = client.post(path + "/drafts")
        self.assertEqual((response.status_code, response.headers["Retry-After"]), (429, "12"))
        self.knowledge.return_value = httpx.Response(503, text="Internal information")
        response = client.post(path + "/drafts")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("Internal information", response.text)
        self.assertEqual(client.get(path).json()["drafts"], [])
        self.provider.select.assert_not_called()

    def test_upstream_generation_failure_is_not_missing_evidence(self):
        client = self.client(provider=False)
        self.knowledge.return_value = httpx.Response(200, json={
            "status": "escalation_required", "citations": [EVIDENCE],
            "escalation": {"reason": "generation_unavailable"},
        })
        result = client.post(self.add(client) + "/drafts").json()
        self.assertEqual(result["reason"], "provider_unavailable")
        self.assertNotIn("retrieve_only", json.loads(self.knowledge.call_args.args[0].content))

    def test_task1_short_retry_and_insufficient_evidence(self):
        client = self.client()
        path = self.add(client)
        self.knowledge.side_effect = [
            httpx.Response(429, headers={"Retry-After": "1"}),
            httpx.Response(200, json={"status": "escalation_required", "citations": []}),
        ]
        with patch("workflow.time.sleep") as sleep:
            result = client.post(path + "/drafts").json()
        sleep.assert_called_once_with(1)
        self.assertEqual(result["reason"], "insufficient_evidence")
        self.provider.select.assert_not_called()

    def test_no_local_provider_reuses_only_a_validated_task1_answer(self):
        client = self.client(provider=False)
        path = self.add(client)
        first = client.post(path + "/drafts").json()
        self.assertEqual(first["reason"], "provider_unavailable")
        self.knowledge.return_value = httpx.Response(200, json=PAYLOAD | {
            "status": "answered", "answer": EVIDENCE["text"], "answer_citation_ids": [1],
        })
        self.assertEqual(client.post(path + "/drafts").json()["draft"]["kind"], "grounded")

    def test_weak_citations_and_provider_failure_abstain(self):
        client = self.client()
        path = self.add(client)
        self.knowledge.return_value = httpx.Response(200, json=PAYLOAD | {
            "citations": [EVIDENCE | {"distance": 0.9}],
        })
        self.assertEqual(client.post(path + "/drafts").json()["reason"], "insufficient_evidence")
        self.provider.select.assert_not_called()
        self.knowledge.return_value = httpx.Response(200, json=PAYLOAD)
        self.provider.select.side_effect = RuntimeError("secret provider error")
        response = client.post(path + "/drafts")
        self.assertEqual(response.json()["reason"], "provider_unavailable")
        self.assertNotIn("secret provider error", response.text)

    def test_request_validation_and_missing_id(self):
        client = self.client()
        self.assertEqual(client.post("/inbox", json=EMAIL | {"body": " "}).status_code, 422)
        self.assertEqual(client.get("/inbox?limit=101").status_code, 422)
        self.assertEqual(client.get("/inbox/999").status_code, 404)
        path = self.add(client, body="  Original message.\n")
        self.assertEqual(client.get(path).json()["body"], "  Original message.\n")
        self.assertEqual(client.post(path + "/review", json={"action": "edit", "version": 0}).status_code, 422)

    def test_import_guide_completes_a_short_selection_without_bypassing_review(self):
        url = "https://support.brilliantdirectories.com/support/solutions/articles/5000558475-guide"
        start = "Open the List Actions menu and select Import Members via CSV File."
        choose = '"Upload CSV File Here" lets the user select a file.'
        begin = 'Select "Begin File Import" for the upload to begin.'
        confirm = "One last verification asks for confirmation: click Yes, Continue"
        passages = [
            EVIDENCE | dict(id=1, source_url=url, text=start),
            EVIDENCE | dict(id=2, source_url=url, text=confirm),
            EVIDENCE | dict(id=3, source_url=url, text=choose+"\n"+begin),
            EVIDENCE | dict(id=4, source_url=url, distance=0.9, text="Click Continue with Import now."),
            EVIDENCE | dict(id=5, text="Click Continue with Import elsewhere."),
        ]
        self.knowledge.return_value = httpx.Response(200,json=dict(status="retrieved",citations=passages))
        self.provider.select.return_value = [Quote(citation_id=1,text=start)]
        client = self.client()
        path = self.add(client,subject="Help",body="How can I import members?")
        reply = client.post(path+"/drafts").json()
        self.assertEqual(reply["status"],"needs_review")
        body = reply["draft"]["body"]
        self.assertEqual([line for line in body.splitlines() if line.startswith("- ")],
                         [f"- {start} [1]",f"- {choose} [3]",f"- {begin} [3]",f"- {confirm} [2]"])
        self.assertEqual(body.count(url),1)
        self.assertEqual(client.post(path+"/simulate-send",json={"version":1}).status_code,409)
        for selected in [[], [Quote(citation_id=1,text="Unsupported.")]]:
            self.provider.select.return_value = selected
            self.assertIsNone(client.post(path+"/drafts").json()["draft"])
            self.assertTrue(client.get(path).json()["approval_blocked"])

    def test_numbered_guide_selection_is_supported_by_both_adapters(self):
        from models import Citation
        source = Citation.model_validate(EVIDENCE | {"text":"Navigate to settings.\nSave changes."})
        for name in ("gemini","claude"):
            sdk = Mock()
            sdk.models.generate_content.return_value.candidates = []
            provider = Provider(name,sdk,"model")
            for ids,expected in [([1,2],["Navigate to settings.","Save changes."]),([1,77],[])]:
                raw = json.dumps({"line_ids":ids})
                sdk.models.generate_content.return_value.text = raw
                sdk.messages.create.return_value.content = [Mock(type="text",text=raw)]
                self.assertEqual([q.text for q in provider.select("How?",[source])],expected)

    def test_sdk_adapters_parse_structured_quote_selection(self):
        encoded = json.dumps({"quotes": [{"citation_id": 1, "text": EVIDENCE["text"]}]})
        from models import Citation

        citation = Citation.model_validate(EVIDENCE)
        for name in ("gemini", "claude"):
            sdk = Mock()
            sdk.models.generate_content.return_value.text = encoded
            sdk.messages.create.return_value.content = [Mock(type="text", text=encoded)]
            quotes = Provider(name, sdk, "test-model").select("How do I import?", [citation])
            self.assertEqual(quotes[0].citation_id, 1)


if __name__ == "__main__":
    unittest.main()
