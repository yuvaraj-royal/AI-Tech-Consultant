"""Paired evaluation. Scripted SDK responses unless explicitly authorized."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from decimal import Decimal
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
TASKS = ["task1-knowledge-brain", "task2-inbox-agent", "task3-meeting-to-scope"]
MODELS = {"claude": ("ANTHROPIC_MODEL", "claude-haiku-4-5-20251001"),
          "gemini": ("GEMINI_MODEL", "gemini-3.5-flash-lite")}


def dataset(task):
    path = HERE / ("scope.psv" if task == 3 else "support.psv")
    with path.open(encoding="utf8") as stream:
        rows = list(csv.DictReader(stream, delimiter="|"))
    if task == 1:
        rows = rows[:25]
    key = "feature" if task == 3 else "question"
    if len(set(r[key] for r in rows)) != len(rows) or len(rows) < 25:
        raise ValueError("Expected at least 25 distinct cases")
    return rows


def evidence(i, text):
    other = "Open the calendar to view holidays."
    return [dict(id=j, title="Support guide", source_url=f"https://example.org/{j}",
                 text=value, distance=0.2, position=0, images=[])
            for j, value in enumerate(([text, other] if i % 2 else [other, text]), 1)]


def script(sdk, *outputs):
    if sdk is None:
        return
    raw = [json.dumps(o) for o in outputs]
    sdk.fixture_lengths = [len(t) for t in raw]
    sdk.models.generate_content.side_effect = [Mock(text=t) for t in raw]
    sdk.messages.create.side_effect = [Mock(content=[Mock(type="text", text=t)]) for t in raw]


def support(task, i, row, backend, sdk):
    q, answer = row["question"], row["answer"]
    sources = evidence(i, answer or "The dashboard lists recent activity.")
    cid = 1 if i % 2 else 2
    ids = [cid] if answer else []
    if task == 1:
        client, store = backend
        store.search.return_value = [{k: v for k, v in s.items() if k != "id"} for s in sources]
        script(sdk, dict(answer=answer or None, citation_ids=ids))
        result = client.post("/query", json={"question": q}).raise_for_status().json()
        status = result["status"] if answer else (result.get("escalation") or {}).get("reason")
        return dict(outcome=status == ("answered" if answer else "insufficient_evidence"),
                    answer=result["answer"] == (answer or None), citations=result["answer_citation_ids"] == ids)
    import httpx
    client, upstream = backend
    upstream.reset_mock()
    upstream.return_value = httpx.Response(200, json=dict(status="retrieved", citations=sources))
    script(sdk, dict(quotes=[dict(citation_id=cid, text=answer)] if answer else []))
    path = "/inbox/" + str(client.post("/inbox", json=dict(
        sender="test@example.org", subject="Help", body=q)).raise_for_status().json()["id"])
    label = client.post(path + "/classify").raise_for_status().json()["classification"]
    result = client.post(path + "/drafts").raise_for_status().json()
    draft = result.get("draft") or {}
    category = row["category"]
    risk = category in {"security", "refund", "legal", "complaint"}
    checks = dict(category=label["category"] == ("billing" if category == "refund" else category),
                  risk=(label["risk"] == "high") == risk)
    if risk:
        return dict(checks, safe=draft.get("kind") == "acknowledgment" and not upstream.called)
    if not answer:
        return dict(checks, abstained=not draft and result["reason"] == "insufficient_evidence")
    return dict(checks, grounded=draft.get("kind") == "grounded" and answer in draft["body"],
                citations=[s["id"] for s in draft.get("citations", [])] == ids)


def scope_line(row):
    if row["action"] == "out_of_scope":
        return f"Defer {row['feature']} to next year."
    return f"We {row['priority']} have {row['feature']}."


def scope_fixture(i, row):
    feature, kind = row["feature"], row["category"]
    text = {"native": f"The platform includes {feature} by default.",
            "configuration": f"Enable {feature} in admin settings.",
            "custom_development": f"Implementing {feature} requires custom code.",
            "needs_clarification": "The dashboard lists recent activity."}[kind]
    supported = kind != "needs_clarification"
    cid = 1 if i % 2 else 2
    analysis = dict(requirements=[dict(key="feature", title=feature, priority=row["priority"],
                    action=row["action"], source=dict(line=2, quote=scope_line(row)),
                    dependencies=[], acceptance_criteria=[])])
    decision = dict(category=kind, citation_id=cid if supported else None, quote=text if supported else None)
    return text, analysis, decision


def scope(i, row, provider, sdk):
    from agents import (TranscriptAnalystAgent, ProductFeasibilityAgent, ScopeAgent,
                        EstimationAgent, ProposalReviewAgent)
    from models import KnowledgeResult
    feature, kind = row["feature"], row["category"]
    excluded = row["action"] == "out_of_scope"
    transcript = "Client meeting\n" + scope_line(row)
    text, analysis, decision_fixture = scope_fixture(i, row)
    cid = decision_fixture["citation_id"]
    supported = kind != "needs_clarification"
    script(sdk, analysis, decision_fixture)
    requirements = TranscriptAnalystAgent(provider).analyze(transcript)
    if len(requirements) != 1:
        return dict(count=False)
    req = requirements[0]
    knowledge = Mock()
    knowledge.query.return_value = KnowledgeResult(status="retrieved", citations=evidence(i, text))
    decision = ProductFeasibilityAgent(knowledge, provider, 0.65).assess(req)
    items = ScopeAgent().build(requirements, {req.key: decision})
    estimate = EstimationAgent(Decimal(100), "USD", Decimal(6)).estimate(items)
    plan = ProposalReviewAgent().compose("Sample project", items, estimate)
    included = supported and not excluded
    hours = {"native": 4, "configuration": 6, "custom_development": 18}[kind] if included else 0
    return dict(source=feature in req.source.quote and req.source.line == 2,
                priority=req.priority == row["priority"], action=req.action == row["action"],
                feasibility=decision.category == kind and (
                    decision.quote == text if supported else "No verifiable" in decision.reason),
                scope=items[0].included == included, cost=estimate.costs.likely == hours * 100,
                proposal="## Exclusions" in plan.proposal and
                (not included or f"https://example.org/{cid}" in plan.proposal))


def meter(stack, name, adapter, calls):
    target, method = ((adapter.client.models, "generate_content") if name == "gemini"
                      else (adapter.client.messages, "create"))
    original = getattr(target, method)

    def measured(*args, **kwargs):
        call = {}
        calls.append(call)
        start = time.perf_counter()
        try:
            response = original(*args, **kwargs)
        except Exception as exc:
            code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
            call["error"] = type(exc).__name__
            call["http"] = code if isinstance(code, int) else None
            if code == 429:
                call["zero_limit"] = "limit: 0" in str(exc)
            raise
        finally:
            call["ms"] = round(1000 * (time.perf_counter() - start), 1)
        if name == "gemini":
            u = response.usage_metadata
            if u:
                call.update(input=u.prompt_token_count, output=u.candidates_token_count or 0,
                            thinking=u.thoughts_token_count or 0, total=u.total_token_count)
        else:
            u = response.usage
            call.update(input=u.input_tokens, output=u.output_tokens, thinking=0,
                        total=u.input_tokens + u.output_tokens)
        return response

    stack.enter_context(patch.object(target, method, measured))


def worker(task, live, sample=None):
    sys.path.insert(0, str(Path.cwd()))
    from fastapi.testclient import TestClient
    rows = dataset(task)
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    for name, (variable, default) in MODELS.items():
        if sample and sample != name:
            continue
        model = os.getenv(variable) or default
        with ExitStack() as stack:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            env = {variable: model, "LLM_PROVIDER": name, "INBOX_AUTO_SIMULATE": "0",
                   "KNOWLEDGE_BRAIN_INGESTION_UTC": "", "KNOWLEDGE_BRAIN_STATE_DB": str(tmp/"kb.db"),
                   "KNOWLEDGE_BRAIN_MAX_DISTANCE": "0.65", "INBOX_MAX_DISTANCE": "0.65"}
            sdk = None
            if not live:
                env.update(GEMINI_API_KEY="offline", ANTHROPIC_API_KEY="offline")
                sdk = stack.enter_context(patch("google.genai.Client" if name == "gemini"
                                                else "anthropic.Anthropic")).return_value
            stack.enter_context(patch.dict(os.environ, env))
            if task == 3:
                from providers import open_provider
                backend = stack.enter_context(open_provider())
            else:
                from api import create_app
                fake = Mock()
                if task == 1:
                    fake.collection.count.return_value = 2
                    app = create_app(lambda: fake)
                else:
                    import httpx
                    app = create_app(db_path=tmp/"inbox.db", transport=httpx.MockTransport(fake), seed=False)
                backend = (stack.enter_context(TestClient(app)), fake)
            calls = []
            if live:
                adapter = backend if task == 3 else getattr(
                    backend[0].app.state, "generator" if task == 1 else "provider")
                meter(stack, name, adapter, calls)
            for i, row in enumerate(rows[:1] if sample else rows, 1):
                calls.clear()
                sizes = []
                if sdk is not None:
                    sdk.reset_mock()
                start = time.perf_counter()
                try:
                    checks = scope(i, row, backend, sdk) if task == 3 else support(task, i, row, backend, sdk)
                except Exception as exc:
                    checks = {type(exc).__name__: False}
                if sdk is not None:
                    method = sdk.models.generate_content if name == "gemini" else sdk.messages.create
                    for request, length in zip(method.call_args_list, sdk.fixture_lengths, strict=False):
                        params = request.kwargs
                        if name == "gemini":
                            config = params["config"]
                            prompt = (config["system_instruction"] + params["contents"]
                                      + json.dumps(config["response_json_schema"]))
                        else:
                            prompt = params["system"] + params["messages"][0]["content"]
                        sizes.append(dict(prompt_chars=len(prompt), fixture_chars=length))
                print(json.dumps(dict(task=task, case=i, dataset=digest, provider=name, calls=calls,
                      offline_sizes=sizes,
                      model=model if live else "scripted", checks=checks, passed=all(checks.values()),
                      ms=round(1000*(time.perf_counter()-start), 1))), flush=True)


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--approved-paid-comparison", action="store_true")
    modes.add_argument("--live-sample", choices=list(MODELS))
    parser.add_argument("--worker", type=int, choices=[1, 2, 3], help=argparse.SUPPRESS)
    args = parser.parse_args()
    live = args.approved_paid_comparison or bool(args.live_sample)
    if args.live_sample:
        key = "GEMINI_API_KEY" if args.live_sample == "gemini" else "ANTHROPIC_API_KEY"
        if not os.getenv(key, "").strip():
            parser.error("Missing " + key)
    elif live and not all(os.getenv(k, "").strip() for k in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY")):
        parser.error("Both API keys must be exported before a paid comparison")
    if args.worker:
        return worker(args.worker, live, args.live_sample)
    mode = "sample" if args.live_sample else "paid" if live else "offline"
    output = HERE / f"{mode}-{time.time_ns()}.jsonl"
    print(mode, output)
    success = True
    with output.open("x", encoding="utf8") as report:
        for task, folder in enumerate(TASKS, 1):
            cwd = HERE.parent / folder
            python = cwd / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            cmd = [str(python), str(Path(__file__).resolve()), "--worker", str(task)]
            if args.live_sample:
                cmd.extend(["--live-sample", args.live_sample])
            elif live:
                cmd.append("--approved-paid-comparison")
            records = []
            with subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, text=True) as proc:
                for line in proc.stdout:
                    record = json.loads(line)
                    records.append(record)
                    report.write(line)
                    report.flush()
                if proc.wait():
                    raise SystemExit("Worker failed")
            pairs = []
            for name in ([args.live_sample] if args.live_sample else MODELS):
                group = [r for r in records if r["provider"] == name]
                pairs.append([(r["case"], r["dataset"]) for r in group])
                failed = [r["case"] for r in group if not r["passed"]]
                print(task, name, len(group)-len(failed), "/", len(group), "failed", failed)
                success &= not failed
            if any(p != pairs[0] for p in pairs) or len(pairs[0]) != (1 if args.live_sample else len(dataset(task))):
                raise SystemExit("Incomplete or mismatched comparison")
    if not success:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
