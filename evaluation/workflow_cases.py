"""Workflow checks shared by the offline rehearsal and both live providers."""
import re

from run import evidence, scope_fixture, scope_line, script

HIGH_RISK = {"refund", "security", "legal", "complaint"}


def follow_up(row):
    # Keep the original sample unchanged, and avoid adding a baseline feature twice.
    addition = "member search" if row["feature"] == "password reset" else "password reset"
    return f"Client: Keep {row['feature']} unchanged. Add {addition} as a new must-have feature.", addition


def prepare_offline(task, num, row, sdk, upstream):
    """Only the network and retrieved passages are scripted. Run the actual API handlers."""
    import httpx
    if task == 3:
        text, analysis, decision = scope_fixture(num, row)
        transcript, addition = follow_up(row)
        change = dict(requirements=[dict(key=addition.replace(" ", "-"), title=addition,
                      priority="must", source=dict(line=1,quote=transcript.split(". ",1)[1]),
                      dependencies=[], acceptance_criteria=[], action="requirement")])
        replies = [analysis]
        if row["action"] != "out_of_scope":
            replies.append(decision)
        script(sdk, *replies, change)
    else:
        answer = row["answer"]
        text = answer or "The dashboard lists recent activity."
        cid = 1 if num % 2 else 2
        if task == 1:
            script(sdk, dict(answer=answer or None, citation_ids=[cid] if answer else []))
        else:
            script(sdk, dict(quotes=[dict(citation_id=cid, text=answer)] if answer else []))
    sources = evidence(num, text)
    upstream.reset_mock()
    sdk.reset_mock()
    if task == 1:
        upstream.search.return_value = [{k:v for k,v in s.items() if k != "id"} for s in sources]
    else:
        upstream.return_value = httpx.Response(200,json=dict(status="retrieved",citations=sources))


def grounded(text, source):
    if not source or source["distance"] > 0.65:
        return False
    return bool(text) and text in {" ".join(line.split()) for line in
                                   re.split(r"(?<=[.!?])\s+|\n+",source["text"])}


def knowledge(row, post, checks, result):
    response = post("/query", {"question":row["question"]})
    answer = response["answer"] or ""
    ids = response["answer_citation_ids"]
    sources = {s["id"]:s for s in response["citations"] if s["id"] in ids}
    result.update(answer=answer, urls={i:s["source_url"] for i,s in sources.items()},
                  escalation=response.get("escalation"), fixture_match=answer == row["answer"])
    if not row["answer"]:
        checks["abstained"] = (response["status"] == "escalation_required" and not answer and
                               not ids and (response.get("escalation") or {}).get("reason") == "insufficient_evidence")
        return
    checks["answered"] = response["status"] == "answered" and not response["escalation"]
    def supported(line):
        match = re.fullmatch(r"\d+\. (.+) \[(\d+)\]",line)
        if match:
            return grounded(match[1],sources.get(int(match[2])))
        return any(grounded(line,s) for s in sources.values())
    lines = [s for s in answer.splitlines() if s and s not in {"**One-time payment**","**Recurring payments**"}]
    checks["citations"] = bool(lines and sources and set(ids)==set(sources)) and all(map(supported,lines))


def inbox(row, client, post, checks, result):
    record = post("/inbox",dict(sender="sample@example.invalid",subject="Help",body=row["question"]),201)
    route = f"/inbox/{record['id']}"
    label = post(route+"/classify")["classification"]
    category = row["category"]
    high = category in HIGH_RISK
    expected = "high" if high else "medium" if category in {"billing","payments","domains"} else "low"
    checks["classification"] = (label["category"] == ("billing" if category=="refund" else category)
                                and label["risk"] == expected)
    r = post(route+"/drafts")
    draft = r["draft"] or {}
    answer = draft.get("body","")
    stored = client.get(route).raise_for_status().json()
    result.update(classification=label, answer=answer, reason=r["reason"],
                  fixture_match=(row["answer"] in answer if row["answer"] else None))
    checks["review"] = stored["status"] == r["status"] == "needs_review" and not stored["reviews"]
    if high:
        from workflow import ACKNOWLEDGMENT
        checks["acknowledgment"] = (draft.get("kind")=="acknowledgment" and not draft["citations"]
            and answer == ACKNOWLEDGMENT and r["reason"]=="high_risk" and draft in stored["drafts"])
    elif not row["answer"]:
        checks["abstained"] = (not draft and r["reason"]=="insufficient_evidence"
                               and stored["approval_blocked"] and not stored["drafts"])
    else:
        sources = {s["id"]:s for s in draft.get("citations",[])}
        quotes = re.findall(r"^- (.+) \[(\d+)\]$",answer,re.M)
        checks["grounded"] = draft.get("kind")=="grounded" and bool(quotes) and all(
            grounded(text,sources.get(int(i))) for text,i in quotes)
        checks["review"] &= draft in stored["drafts"] and not stored["approval_blocked"]
        result["urls"] = {i:s["source_url"] for i,s in sources.items()}


def import_quality(answer):
    # Separate the documented live completeness rubric from synthetic exact matches.
    return {
        "open": bool(re.search(r"import members via csv|member import",answer,re.I)),
        "choose_file": bool(re.search(r"upload csv file|select a csv|choose.*file",answer,re.I)),
        "begin": "begin file import" in answer.lower(),
        "confirm": "yes, continue" in answer.lower(),
    }


def scope(row, client, post, checks, result):
    transcript = "Client meeting\n" + scope_line(row)
    project = post("/projects",dict(name="Workflow evaluation",transcript=transcript),201)
    route = f"/projects/{project['id']}"
    text, addition = follow_up(row)
    follow = dict(transcript=text)
    post(route+"/comparisons",follow,409)
    checks["baseline_required"] = True
    v = post(route+"/versions",expected=201)
    plan = v["plan"]
    result["plan"] = plan
    checks["pending"] = v["status"]=="pending" and v["version"]==1
    excluded = row["action"]=="out_of_scope"
    expected = row["category"]
    included = not excluded and expected!="needs_clarification"
    items = plan["items"]
    checks["extraction"] = len(items)==1
    if items:
        item = items[0]
        req, decision = item["requirement"],item["feasibility"]
        checks["extraction"] &= (row["feature"].casefold() in req["source"]["quote"].casefold()
            and req["priority"] == row["priority"] and req["action"] == row["action"]
            and req["kind"]=="feature" and req["source"]["line"]==2)
        checks["scope"] = item["included"] == included
        if excluded:
            checks["exclusion"] = ("Explicitly excluded" in (item["exclusion"] or "")
                                   and not decision["citation"] and req["title"] in plan["proposal"].partition("## Exclusions")[2])
        elif included:
            checks["feasibility"] = decision["category"]==expected
            checks["citation"] = (grounded(decision.get("quote"),decision.get("citation"))
                                   and decision["citation"]["source_url"] in plan["proposal"])
        else:
            checks["clarification"] = (decision["category"]=="needs_clarification"
                and not decision.get("citation") and "unavailable" not in decision["reason"].lower()
                and "did not match" not in decision["reason"]
                and req["title"] in plan["proposal"].partition("## Pending clarification")[2].partition("## Exclusions")[0])
    hours = {"native":4,"configuration":6,"custom_development":18}[expected] if included else 0
    estimate = plan["estimate"]
    checks["estimate"] = (float(estimate["costs"]["likely"])==hours*100
                          and float(estimate["total_hours"]["likely"])==hours)
    result["fixture_match"] = all(checks.values())
    version = route+"/versions/1"
    approved = post(version+"/review",dict(action="approve",feedback="Isolated workflow test"))
    checks["approved"] = (approved["status"]=="approved" and approved["plan"]==plan
                          and client.get(route).json()["approved_version"]==1)
    comparison = post(route+"/comparisons",follow,201)
    result["comparison"] = comparison
    changes = comparison["changes"]
    checks["change"] = (comparison["baseline_version"]==1 and len(changes)==1
        and changes[0]["kind"]=="added" and changes[0]["before"] is None
        and addition in changes[0]["source"]["quote"].casefold()
        and (changes[0]["after"] or {}).get("priority")=="must")
    checks["unchanged"] = (client.get(version).json()==approved and
        client.get(route+"/comparisons").json()==[comparison] and
        client.get(route+"/versions").json()==[approved] and client.get(route).json()["approved_version"]==1)
