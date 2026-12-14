# Task 3 · Meeting to Scope

Task 3 turns a client meeting into a reviewable proposal. It stores transcripts, proposal versions,
review decisions and follow-up comparisons in its own SQLite database. Product evidence comes
through Task 1's POST /query endpoint. Task 3 has no vector database of its own.

## Windows PowerShell setup

From the repository root:

```powershell
Set-Location .\task3-meeting-to-scope
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -B -m unittest discover -v
.\.venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8002 --env-file .env
```

Task 1 defaults to http://127.0.0.1:8000. Set TASK1_URL if it runs elsewhere.
Configure Gemini in the local .env with LLM_PROVIDER=gemini, GEMINI_API_KEY and optionally GEMINI_MODEL.
For Claude use LLM_PROVIDER=claude, ANTHROPIC_API_KEY and optionally ANTHROPIC_MODEL.
Keep credentials in environment variables or the ignored .env. If the selected key is missing,
annotated transcripts are supported and product feasibility stays open for human review.
Task 1 still receives the requirement query in this mode. Task 1 may itself have a provider enabled.

## Interview walkthrough

Open http://127.0.0.1:8002/docs, or run this in a second PowerShell window from the Task 3 folder.

```powershell
$base = "http://127.0.0.1:8002"
Invoke-RestMethod "$base/health"
$kickoff = Get-Content .\examples\greenway-kickoff.txt -Encoding UTF8 -Raw
$project = Invoke-RestMethod -Method Post -Uri "$base/projects" -ContentType "application/json; charset=utf-8" -Body (@{
    name = "Greenway Contractors Directory"
    transcript = $kickoff
} | ConvertTo-Json)
$item = "$base/projects/$($project.id)"
$draft = Invoke-RestMethod -Method Post -Uri "$item/versions"
$draft.plan.proposal
$draft.plan.estimate | ConvertTo-Json -Depth 6
Invoke-RestMethod -Method Post -Uri "$item/versions/$($draft.version)/review" -ContentType "application/json" -Body '{"action":"approve","feedback":"Reviewed the kickoff baseline and exclusions."}' | Out-Null
$followUp = Get-Content .\examples\greenway-follow-up.txt -Encoding UTF8 -Raw
$diff = Invoke-RestMethod -Method Post -Uri "$item/comparisons" -ContentType "application/json; charset=utf-8" -Body (@{
    transcript = $followUp
} | ConvertTo-Json)
$diff.changes | Select-Object kind, source
Invoke-RestMethod "$item/versions"
Invoke-RestMethod "$item/comparisons"
```

The follow-up contains one modification, removal, addition and explicit exclusion. An unmentioned
requirement remains in the baseline. To adopt changes, submit a consolidated transcript as the
optional body of POST /projects/{id}/versions, then approve that version.
Only the latest pending version can be approved or rejected. A rejected version remains available
in history, and the previous approved version stays active.

The examples folder also includes Northline Association and Harbor Market Guide transcripts.
Their bracketed facilitator notes make extraction reproducible. Configure a provider to process
ordinary unannotated transcripts.

## Agent roles and estimates

| Agent | Responsibility |
| --- | --- |
| Transcript Analyst | Extracts priorities, dependencies, acceptance criteria and exact quotes with numbered transcript lines. |
| Product Feasibility | Queries Task 1 and classifies native functionality, setup, custom work or clarification. Supported decisions require a relevant Task 1 citation and a verified quote. |
| Scope | Orders included requirements by dependencies and priority. Unresolved work, explicit exclusions and blocked prerequisites stay outside the estimate. |
| Estimation | Uses transparent effort bands and configurable rates. |
| Proposal and Review | Produces a client proposal with references, deliverables, exclusions, timeline and costs. Computes change proposals against the approved version. |

Base implementation hours (low / likely / high) are 1 / 2 / 4 for native features, 2 / 4 / 8 for
configuration and 8 / 16 / 32 for custom development. Acceptance verification adds 1 / 2 / 3 hours
per explicit criterion, with one verification allowance per included requirement as the minimum.
If criteria are absent the proposal asks the reviewer to confirm them. Costs multiply the total
hours by SCOPE_HOURLY_RATE in SCOPE_CURRENCY. The working-day range rounds up sequential effort
using SCOPE_PRODUCTIVE_HOURS_PER_DAY. The defaults are USD 100 per hour and six productive hours
per day. Taxes, subscriptions, external dependencies' waiting time and excluded work are outside
the estimate. The proposal is a planning estimate subject to human review.

For a credential-free demonstration of a populated proposal and exact estimate totals, run the
automated suite. It supplies mocked Task 1 citations and feasibility decisions. A live Task 1
failure, rate limit, weak retrieval, or unverified feasibility quote produces needs_clarification
without an invented deliverable. A failing transcript provider returns 503 and stores no proposal.
Run the review API on loopback for local demonstrations.
