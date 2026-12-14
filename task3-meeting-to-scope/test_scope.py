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
from models import Analysis, FeasibilityDecision
from providers import Provider, ProviderUnavailable


EXAMPLES = Path(__file__).resolve().parent / "examples"


class EvidenceProvider:
    name = "mock"

    def structured(self, instructions, payload, schema):
        data = json.loads(payload)
        assert schema is FeasibilityDecision
        excerpt = data["excerpts"][0]
        return schema(category="configuration", citation_id=excerpt["id"], quote=excerpt["text"])


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "tests.sqlite3"
        self.enterContext(patch.dict(os.environ, {
            "TASK1_URL": "http://127.0.0.1:8000", "SCOPE_HOURLY_RATE": "125",
            "SCOPE_PRODUCTIVE_HOURS_PER_DAY": "6", "SCOPE_CURRENCY": "USD",
            "SCOPE_MAX_DISTANCE": "0.65",
        }))
        self.calls = []
        self.fail = False
        self.weak = False
        self.fail_member_prerequisite = False
        self.evidence_text = "Configure the documented workflow in the administrator dashboard."

    def knowledge(self, request):
        self.assertEqual((request.method, request.url.port, request.url.path), ("POST", 8000, "/query"))
        question = json.loads(request.content)["question"]
        self.calls.append(question)
        if self.fail or self.fail_member_prerequisite and "service categories" in question:
            return httpx.Response(429, text="Private provider details")
        return httpx.Response(200, json={
            "status": "retrieved", "citations": [{
                "id": 4, "title": "Support workflow", "source_url": "https://example.com/support",
                "text": self.evidence_text,
                "distance": 0.9 if self.weak else 0.2,
            }],
        })

    def app(self, provider):
        return create_app(db_path=self.path, transport=httpx.MockTransport(self.knowledge),
                          provider_factory=lambda: nullcontext(provider))

    def client(self, provider=EvidenceProvider()):
        return self.enterContext(TestClient(self.app(provider)))

    def project(self, client, example="greenway-kickoff", text=None):
        if text is None:
            text = (EXAMPLES / (example + ".txt")).read_text(encoding="utf-8-sig")
        response = client.post("/projects", json={"name": "Test project", "transcript": text})
        self.assertEqual(response.status_code, 201, response.text)
        return f'/projects/{response.json()["id"]}'

    def generate(self, client, path):
        response = client.post(path + "/versions")
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_five_role_pipeline_citations_dependencies_and_costs(self):
        client = self.client()
        path = self.project(client)
        version = self.generate(client, path)
        self.assertEqual(version["status"], "pending")
        self.assertEqual(len(self.calls), 3)
        plan = version["plan"]
        self.assertEqual([i["requirement"]["key"] for i in plan["items"]],
                         ["category-import", "member-import", "email-forwarding", "legacy-reviews"])
        self.assertEqual(plan["items"][1]["requirement"]["dependencies"], ["category-import"])
        self.assertEqual(plan["items"][0]["requirement"]["source"]["line"], 4)
        self.assertEqual(plan["items"][0]["requirement"]["acceptance_criteria"][0]["line"], 5)
        self.assertEqual(plan["items"][0]["feasibility"]["citation"]["id"], 4)
        self.assertEqual(len(plan["estimate"]["tasks"]), 6)
        self.assertEqual(plan["estimate"]["total_hours"], {"low": "9", "likely": "18", "high": "33"})
        self.assertEqual(plan["estimate"]["costs"], {"low": "1125.00", "likely": "2250.00", "high": "4125.00"})
        self.assertEqual(plan["estimate"]["working_days"], {"low": "2", "likely": "3", "high": "6"})
        self.assertIn("https://example.com/support", plan["proposal"])
        self.assertIn("Exclusions", plan["proposal"])
        self.assertEqual(client.get("/docs").status_code, 200)

    def test_follow_up_and_persisted_review(self):
        text = (EXAMPLES / "greenway-follow-up.txt").read_text(encoding="utf-8-sig")
        with TestClient(self.app(EvidenceProvider())) as client:
            path = self.project(client)
            baseline = self.generate(client, path)
            self.assertEqual(client.post(path + "/comparisons", json={"transcript": text}).status_code, 409)
            reviewed = client.post(path + "/versions/1/review", json={
                "action": "approve", "feedback": "Approved for planning",
            })
            self.assertEqual(reviewed.json()["status"], "approved")
            follow_up = client.post(path + "/comparisons", json={"transcript": text})
            self.assertEqual(follow_up.status_code, 201, follow_up.text)
            changes = follow_up.json()["changes"]
            self.assertEqual([change["kind"] for change in changes],
                             ["modified", "removed", "added", "out_of_scope"])
            self.assertEqual(changes[0]["before"]["key"], "member-import")
            self.assertIsNone(changes[1]["after"])
            self.assertEqual(follow_up.json()["baseline_version"], baseline["version"])
            self.assertEqual(len(self.calls), 3)
        with TestClient(self.app(EvidenceProvider())) as client:
            self.assertEqual(client.get(path).json()["approved_version"], 1)
            self.assertEqual(len(client.get(path + "/comparisons").json()), 1)
            self.assertEqual(client.get(path + "/versions/1").json()["feedback"], "Approved for planning")

    def test_revisions_rejection_and_stale_approval(self):
        client = self.client()
        path = self.project(client)
        self.generate(client, path)
        revised = client.post(path + "/versions", json={"transcript":
            "[REQ category-import must] Import five categories from a CSV file."
        })
        self.assertEqual(revised.json()["version"], 2)
        self.assertEqual(client.post(path + "/versions/1/review", json={"action": "approve"}).status_code, 409)
        self.assertEqual(client.post(path + "/versions/2/review", json={"action": "reject"}).json()["status"],
                         "rejected")
        self.assertIsNone(client.get(path).json()["approved_version"])
        self.assertEqual(client.post(path + "/versions/2/review", json={"action": "approve"}).status_code, 409)

    def test_task1_failure_and_weak_evidence_do_not_create_delivery_commitments(self):
        client = self.client()
        path = self.project(client, example="northline-kickoff")
        self.fail = True
        result = self.generate(client, path)["plan"]
        self.assertEqual(result["estimate"]["tasks"], [])
        self.assertIn("Task 1 evidence is unavailable", result["items"][0]["exclusion"])
        self.fail = False
        self.weak = True
        result = self.generate(client, path)["plan"]
        self.assertEqual(result["estimate"]["costs"]["likely"], "0.00")
        self.assertIn("relevance cutoff", result["items"][0]["exclusion"])

    def test_unresolved_dependency_is_excluded(self):
        self.fail_member_prerequisite = True
        client = self.client()
        plan = self.generate(client, self.project(client))["plan"]
        items = {item["requirement"]["key"]: item for item in plan["items"]}
        self.assertFalse(items["member-import"]["included"])
        self.assertIn("prerequisite", items["member-import"]["exclusion"])

    def test_missing_provider_and_invalid_annotations(self):
        client = self.client(provider=None)
        annotated = self.project(client, example="harbor-kickoff")
        result = self.generate(client, annotated)
        self.assertEqual(result["plan"]["estimate"]["tasks"], [])
        self.assertEqual(len(self.calls), 3)
        unannotated = self.project(client, text="Client: We need a CSV import.")
        response = client.post(unannotated + "/versions")
        self.assertEqual(response.status_code, 422)
        invalid = self.project(client, text="[REQ csv must] Import CSV.\n[DEP csv absent]")
        self.assertEqual(client.post(invalid + "/versions").status_code, 422)

    def test_passage_ids_are_resolved_only_from_retrieved_evidence(self):
        from models import PassageDecision
        self.evidence_text = "Guide\nMembers can search listings."
        provider = Mock()
        provider.name = "gemini"
        provider.structured.side_effect = [PassageDecision(category="native", passage_id=i)
                                           for i in (2, 999)]
        client = self.client(provider)
        path = self.project(client, text="[REQ search must] Search listings.")
        item = self.generate(client, path)["plan"]["items"][0]
        self.assertEqual(item["feasibility"]["quote"], "Members can search listings.")
        plan = self.generate(client, path)["plan"]
        self.assertFalse(plan["items"][0]["included"])
        self.assertEqual(plan["estimate"]["tasks"], [])

    def test_project_constraints_are_preserved_without_feature_estimates(self):
        provider = Mock(name="analyst")
        provider.name = "gemini"
        lines = ["Our preferred launch timeline is four weeks.",
                 "Please provide an estimated cost before we approve the project.",
                 "Visitors should search businesses."]
        extraction = Analysis(requirements=[
            dict(kind="feature" if i == 3 else "project_constraint", title=line, key=f"item-{i}",
                 priority="should", action="requirement", dependencies=[], acceptance_criteria=[],
                 source=dict(line=i, quote=line)) for i, line in enumerate(lines, 1)])
        provider.structured.side_effect = [
            extraction, FeasibilityDecision(category="needs_clarification", citation_id=None, quote=None)]
        client = self.client(provider)
        plan = self.generate(client, self.project(client, text="\n".join(lines)))["plan"]
        self.assertEqual(self.calls, [lines[2]])
        self.assertEqual(plan["estimate"]["tasks"], [])
        self.assertEqual(sum(i["included"] for i in plan["items"]), 2)
        self.assertIn(lines[1], plan["proposal"].split("## Project constraints")[1].split("## Pending")[0])
        self.assertIn(lines[2], plan["proposal"].split("## Pending clarification")[1].split("## Exclusions")[0])

    def test_raw_transcript_validates_quote_and_provider_failures(self):
        provider = Mock()
        provider.name = "gemini"
        entry = {
            "key": "category-import", "title": "Import categories", "priority": "must",
            "source": {"line": 1, "quote": "Import categories from CSV."},
            "dependencies": [], "acceptance_criteria": [], "action": "requirement",
        }

        def respond(instructions, context, schema):
            if schema is Analysis:
                return Analysis(requirements=[entry])
            return FeasibilityDecision(category="native", citation_id=4, quote="Invented evidence.")

        provider.structured.side_effect = respond
        client = self.client(provider)
        path = self.project(client, text="Client: Import categories from CSV.")
        result = self.generate(client, path)
        self.assertEqual(result["plan"]["items"][0]["feasibility"]["category"], "needs_clarification")
        entry["source"]["quote"] = "Invented client statement."
        self.assertEqual(client.post(path + "/versions").status_code, 422)
        provider.structured.side_effect = ProviderUnavailable("internal provider message")
        response = client.post(path + "/versions")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("internal provider message", response.text)

    def test_gemini_schema_is_compact_but_validation_stays_strict(self):
        sdk = Mock()
        sdk.models.generate_content.return_value.text = json.dumps({
            "requirements": [dict(key="invalid key", title="Test", priority="must",
                                  source=dict(line=1, quote="Test"), dependencies=[],
                                  acceptance_criteria=[], action="requirement")]
        })
        with self.assertRaises(ProviderUnavailable):
            Provider("gemini", sdk, "test").structured("extract", "Test", Analysis)
        schema = sdk.models.generate_content.call_args.kwargs["config"]["response_json_schema"]
        self.assertNotIn("maxItems", json.dumps(schema))
        self.assertNotIn("pattern", json.dumps(schema))
        self.assertIn("title", schema["$defs"]["Requirement"]["properties"])

    def test_both_provider_adapters_parse_structured_json(self):
        sdk = Mock()
        raw = '{"category":"native","citation_id":4,"quote":"Built-in."}'
        sdk.models.generate_content.return_value.text = raw
        sdk.messages.create.return_value.content = [Mock(type="text", text=raw)]
        for name in ("gemini", "claude"):
            result = Provider(name, sdk, "test-model").structured("instruction", "payload", FeasibilityDecision)
            self.assertEqual(result.category, "native")
        self.assertIn('"citation_id"', sdk.messages.create.call_args.kwargs["system"])

    def test_native_and_custom_work_need_explicit_task1_evidence(self):
        provider = Mock()
        provider.name = "mock"
        provider.structured.return_value = FeasibilityDecision(
            category="native", citation_id=4,
            quote="Configure the documented workflow in the administrator dashboard.",
        )
        client = self.client(provider)
        path = self.project(client, text="[REQ csv must] Import a CSV file.")
        self.assertEqual(self.generate(client, path)["plan"]["items"][0]["feasibility"]["category"], "native")
        provider.structured.return_value.category = "custom_development"
        self.assertEqual(self.generate(client, path)["plan"]["items"][0]["feasibility"]["category"],
                         "needs_clarification")
        self.evidence_text = "This import integration requires custom API code."
        provider.structured.return_value.quote = self.evidence_text
        self.assertEqual(self.generate(client, path)["plan"]["items"][0]["feasibility"]["category"],
                         "custom_development")
