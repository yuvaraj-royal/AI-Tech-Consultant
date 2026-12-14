# Task 2 · AI Inbox Agent

The service seeds 52 synthetic Brilliant Directories support emails into its own SQLite database. Seeding is idempotent. Task 1 remains the only source of retrieved knowledge. Task 2 has no mail transport.

## Install and run

Run from the repository root in PowerShell.

```powershell
Set-Location .\task2-inbox-agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8001 --env-file .env
```

Keep Task 1 running at `http://127.0.0.1:8000`, or set `TASK1_URL` in Task 2's `.env`. For Gemini set `LLM_PROVIDER=gemini` and `GEMINI_API_KEY`. For Claude set `LLM_PROVIDER=claude` and `ANTHROPIC_API_KEY`. Use `GEMINI_MODEL` or `ANTHROPIC_MODEL` to override the defaults. With `LLM_PROVIDER=retrieval_only`, Task 2 can reuse a verified answer from Task 1. If Task 1 returns excerpts alone, a human can create the reply by editing version 0.

## Verify

Open http://127.0.0.1:8001/docs or run these commands in a separate PowerShell terminal.

```powershell
$inboxUrl = "http://127.0.0.1:8001"
Invoke-RestMethod "$inboxUrl/health"
Invoke-RestMethod "$inboxUrl/inbox?limit=5"
$email = Invoke-RestMethod -Method Post -Uri "$inboxUrl/inbox" -ContentType "application/json" -Body '{"sender":"demo@inbox.example","subject":"Duplicate renewal","body":"Please refund a duplicate annual renewal charge."}'
$item = "$inboxUrl/inbox/$($email.id)"
Invoke-RestMethod -Method Post -Uri "$item/classify"
$draft = Invoke-RestMethod -Method Post -Uri "$item/drafts"
$version = $draft.draft.version
Invoke-RestMethod -Method Post -Uri "$item/review" -ContentType "application/json" -Body (@{action="approve";version=$version;feedback="Reviewed acknowledgment"} | ConvertTo-Json)
Invoke-RestMethod -Method Post -Uri "$item/simulate-send" -ContentType "application/json" -Body (@{version=$version} | ConvertTo-Json)
Invoke-RestMethod "$item"
```

This high-risk example uses the acknowledgment draft. To exercise Task 1 retrieval, create a routine email asking how to import categories from a CSV file, then run classification and drafting for its ID. A grounded draft includes cited Task 1 excerpts. If evidence is weak or generation is unavailable, the draft response explains why it needs review. An edit creates a new version and requires approval of that version. Use `action: "edit"` with `version`, `body`, and optional `feedback`, or use `action: "reject"` with `version` and optional `feedback`.

The API is designed for local testing. Keep the listener on loopback. Classification uses keyword rules, so a human should review the risk flags. The review endpoints assume the local operator is authorized.

Run the automated tests from the Task 2 folder.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -v
```

## Verify autonomous simulation

A category becomes eligible after 20 distinct, grounded drafts in a row are approved
unchanged by a human and then simulated as sent. Edits, rejections, and nonqualifying
manual sends reset that category. Autonomous sends neither advance nor reset the streak.
Reviews, qualifying sends, resets, autonomous sends, and blocked attempts in eligible
categories are recorded in SQLite. Existing inbox and review history stays available.
Sends made before this feature was installed do not count toward the new streak.

For a live check without changing the existing inbox, start a second Task 2 instance
from the Task 2 directory. Task 1 must be running, and either Task 1 must supply an
answered response or Task 2 must have Gemini or Claude configured. This live check
can make provider calls. The automated tests use mocks.

```powershell
$env:INBOX_DB = Join-Path ([IO.Path]::GetTempPath()) ("inbox-autonomy-" + [guid]::NewGuid() + ".sqlite3")
$env:INBOX_SEED_SYNTHETIC = "0"
$env:INBOX_AUTO_SIMULATE = "1"
.\.venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8002 --env-file .env
```

In a second PowerShell terminal:

```powershell
$base = "http://127.0.0.1:8002"
function New-CategoryDraft {
    $email = Invoke-RestMethod -Method Post -Uri "$base/inbox" -ContentType "application/json" -Body (@{
        sender = "demo@inbox.example"
        subject = "Import categories"
        body = "How do I import categories from a CSV file?"
    } | ConvertTo-Json)
    $item = "$base/inbox/$($email.id)"
    $result = Invoke-RestMethod -Method Post -Uri "$item/drafts"
    if ($result.draft.kind -ne "grounded") { throw "No grounded draft. Check Task 1 and provider configuration." }
    [pscustomobject]@{ Item = $item; Status = $result.status; Version = $result.draft.version }
}

$pending = New-CategoryDraft
1..20 | ForEach-Object {
    $case = New-CategoryDraft
    $approval = @{ action = "approve"; version = $case.Version } | ConvertTo-Json
    $send = @{ version = $case.Version } | ConvertTo-Json
    Invoke-RestMethod -Method Post -Uri "$($case.Item)/review" -ContentType "application/json" -Body $approval | Out-Null
    Invoke-RestMethod -Method Post -Uri "$($case.Item)/simulate-send" -ContentType "application/json" -Body $send | Out-Null
}

Invoke-RestMethod "$base/categories/stats" | Where-Object category -eq "members"
(New-CategoryDraft).Status
$reject = @{ action = "reject"; version = $pending.Version; feedback = "Verify the reset" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$($pending.Item)/review" -ContentType "application/json" -Body $reject | Out-Null
Invoke-RestMethod "$base/categories/stats" | Where-Object category -eq "members"
Invoke-RestMethod "$base/categories/members/audit?limit=3"
```

Expect streak 20 with eligibility enabled, then `simulated_sent`, then streak 0 with
eligibility disabled. The audit shows the rejection reset and the autonomous send.
Set `INBOX_AUTO_SIMULATE=0` and restart to require manual review even for eligible categories.
