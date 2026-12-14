from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
import httpx

from api import create_app


EVIDENCE = {
    "id": 1, "title": "CSV import", "source_url": "https://example.org/import",
    "text": "Upload a CSV in the category import screen.", "distance": 0.2,
}
ANSWER = {"status": "answered", "citations": [EVIDENCE],
          "answer": EVIDENCE["text"], "answer_citation_ids": [1]}


class AutonomyTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "inbox.sqlite3"
        self.http = Mock(return_value=httpx.Response(200, json=ANSWER))
        self.enterContext(patch.dict(os.environ, {
            "INBOX_AUTO_SIMULATE": "1", "INBOX_MAX_DISTANCE": "0.65",
            "TASK1_URL": "http://127.0.0.1:8000",
        }))

    def app(self):
        return create_app(db_path=self.path, seed=False, transport=httpx.MockTransport(self.http),
                          provider_factory=nullcontext)

    def client(self):
        return self.enterContext(TestClient(self.app()))

    def generate(self, client, subject="Import categories", body="Can I upload categories from CSV?"):
        item = client.post("/inbox", json={
            "sender": "test@inbox.example", "subject": subject, "body": body,
        }).json()
        path = f'/inbox/{item["id"]}'
        response = client.post(path + "/drafts")
        self.assertEqual(response.status_code, 200)
        return path, response.json()

    def approve(self, client, path, version=1):
        response = client.post(path + "/review", json={"action": "approve", "version": version})
        self.assertEqual(response.status_code, 200)
        return response

    def send(self, client, path, version=1):
        return client.post(path + "/simulate-send", json={"version": version})

    def train(self, client, amount, subject="Import categories"):
        for _ in range(amount):
            path, result = self.generate(client, subject=subject)
            self.assertEqual(result["status"], "needs_review")
            self.approve(client, path)
            self.assertEqual(self.send(client, path).status_code, 200)

    def stats(self, client, category="members"):
        return next(row for row in client.get("/categories/stats").json() if row["category"] == category)

    def test_threshold_only_counts_approval_plus_unique_send(self):
        client = self.client()
        self.train(client, 19)
        self.assertEqual(self.stats(client)["streak"], 19)
        self.assertFalse(self.stats(client)["eligible"])
        path, result = self.generate(client)
        self.assertEqual(result["status"], "needs_review")
        self.approve(client, path)
        self.assertFalse(self.stats(client)["eligible"])

        def simulate(_):
            return self.send(client, path).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(simulate, range(2))), [200, 200])
        self.assertEqual(self.stats(client)["streak"], 20)
        self.assertTrue(self.stats(client)["eligible"])
        self.assertEqual(self.stats(client, "billing")["streak"], 0)

        auto_path, result = self.generate(client)
        self.assertEqual(result["status"], "simulated_sent")
        self.assertEqual(client.get(auto_path).json()["reviews"], [])
        self.assertEqual(self.send(client, auto_path).status_code, 200)
        self.assertEqual(self.stats(client)["streak"], 20)
        events = client.get("/categories/members/audit?limit=100").json()
        self.assertEqual(len(events), 21)
        self.assertEqual(events[0]["event"], "autonomous_send")

    def test_edits_and_rejections_reset_only_their_category(self):
        client = self.client()
        pending, _ = self.generate(client)
        self.train(client, 20)
        self.train(client, 1, "Billing invoice")
        edit = client.post(pending + "/review", json={
            "action": "edit", "version": 1, "body": "Edited response", "feedback": "Corrected wording",
        })
        self.assertEqual(edit.status_code, 200)
        self.assertFalse(self.stats(client)["eligible"])
        self.assertEqual(self.stats(client)["streak"], 0)
        self.assertEqual(self.stats(client, "billing")["streak"], 1)
        self.approve(client, pending, 2)
        self.assertEqual(self.send(client, pending, 2).status_code, 200)
        self.assertEqual(self.stats(client)["streak"], 0)

        self.train(client, 2)
        path, _ = self.generate(client)
        self.assertEqual(client.post(path + "/review", json={
            "action": "reject", "version": 1, "feedback": "Wrong support article",
        }).status_code, 200)
        self.assertEqual(self.stats(client)["streak"], 0)
        audit = client.get("/categories/members/audit").json()
        self.assertEqual(audit[0]["reason"], "reject")
        self.assertIn("edit", {entry["reason"] for entry in audit})
        self.assertEqual(client.get(path).json()["reviews"][0]["feedback"], "Wrong support article")

    def test_eligibility_persists_and_can_be_disabled(self):
        with TestClient(self.app()) as client:
            self.train(client, 20)
        with patch.dict(os.environ, {"INBOX_AUTO_SIMULATE": "0"}), TestClient(self.app()) as client:
            self.assertTrue(self.stats(client)["eligible"])
            self.assertFalse(self.stats(client)["autonomous_enabled"])
            _, result = self.generate(client)
            self.assertEqual(result["status"], "needs_review")
        with TestClient(self.app()) as client:
            self.assertEqual(len(client.get("/categories/members/audit").json()), 20)
            self.assertEqual(self.generate(client)[1]["status"], "simulated_sent")

    def test_refunds_legal_security_complaints_and_weak_evidence_never_autosend(self):
        client = self.client()
        self.train(client, 20, "Billing invoice")
        self.train(client, 20)
        for subject in ("Refund a charge", "Legal issue", "Security incident", "Formal complaint"):
            with self.subTest(subject=subject):
                self.http.reset_mock()
                path, result = self.generate(client, subject)
                self.assertEqual(result["status"], "needs_review")
                self.assertEqual(result["reason"], "high_risk")
                self.assertEqual(result["draft"]["kind"], "acknowledgment")
                self.assertEqual(self.send(client, path).status_code, 409)
                self.http.assert_not_called()
        self.assertTrue(self.stats(client, "billing")["eligible"])
        event = client.get("/categories/billing/audit?limit=1").json()[0]
        self.assertEqual((event["event"], event["reason"]), ("autonomy_blocked", "high_risk"))

        self.http.return_value = httpx.Response(200, json=ANSWER | {
            "citations": [EVIDENCE | {"distance": 0.9}],
        })
        path, result = self.generate(client)
        self.assertEqual(result["reason"], "insufficient_evidence")
        self.assertIsNone(result["draft"])
        self.assertEqual(self.send(client, path).status_code, 409)
        self.assertTrue(self.stats(client)["eligible"])
        event = client.get("/categories/members/audit?limit=1").json()[0]
        self.assertEqual((event["event"], event["reason"]), ("autonomy_blocked", "insufficient_evidence"))

    def test_member_import_walkthrough_stays_pending_for_eligible_category(self):
        client = self.client()
        self.train(client, 20)
        path, result = self.generate(client, subject="Member import", body="How can I import members?")
        self.assertTrue(self.stats(client)["eligible"])
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(self.send(client, path).status_code, 409)

    def test_retry_after_failure_requires_review_even_if_category_is_eligible(self):
        client = self.client()
        self.train(client, 20)
        self.http.return_value = httpx.Response(200, json={"status": "retrieved", "citations": []})
        path, result = self.generate(client)
        self.assertIsNone(result["draft"])
        self.http.return_value = httpx.Response(200, json=ANSWER)
        result = client.post(path + "/drafts").json()
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["draft"]["version"], 1)
        self.assertEqual(self.send(client, path).status_code, 409)

    def test_edited_email_never_autosends_even_if_later_regenerated(self):
        client = self.client()
        pending, _ = self.generate(client)
        self.assertEqual(client.post(pending + "/review", json={
            "action": "edit", "version": 1, "body": "Human draft",
        }).status_code, 200)
        self.train(client, 20)
        self.assertEqual(client.post(pending + "/drafts").json()["status"], "needs_review")
