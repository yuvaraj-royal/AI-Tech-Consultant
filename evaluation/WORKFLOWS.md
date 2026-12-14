# Application workflow evaluation

Run the PowerShell commands from the AI-Tech root. Use the existing virtual environment in each service directory, with its requirements installed. The parent CLI uses standard-library Python. The 25 Knowledge, 30 Inbox and 25 Scope cases come from the original PSV files. The follow-ups are extra checks on each proposal, not additional primary cases.

## Offline, no credentials

```powershell
python evaluation/workflow_sample.py --provider gemini
python evaluation/workflow_sample.py --provider claude
.\task1-knowledge-brain\.venv\Scripts\python.exe -m unittest discover -s evaluation
```

Offline mode uses the real FastAPI endpoints and temporary service databases with scripted provider responses and fixture evidence. No API key, network, running backend or installed index is required. Scores validate the harness and application contracts only. The separate run.py component harness uses fixtures even in its live modes.

## Live prerequisites

Use a cached local embedding model and the existing Task 1 Chroma index. The workflow runner starts an isolated loopback retrieval service for Tasks 2 and 3. It disables scheduled ingestion, synthetic seeding and autonomous sending. All generated projects, escalations, drafts and approvals use temporary state. Do not edit or rebuild the index between paired runs. These checks use application HTTP handlers and provider APIs and do not exercise the browser.

Each worker reads the selected key from the process environment or its task-local .env. A single process key is recommended to avoid differing account quotas. Use a private PowerShell session. The following optional Claude setup prompts without placing a key in command history. Use an existing authorized Anthropic API key. Having a Claude chat subscription alone does not supply a key.

```powershell
$env:ANTHROPIC_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Anthropic API key' -AsSecureString)).Password
$env:ANTHROPIC_MODEL = 'claude-haiku-4-5-20251001'
```

For Gemini use GEMINI_API_KEY and GEMINI_MODEL (default gemini-3.5-flash-lite). Provider selection is temporary and does not change service configuration. The runner takes model overrides from process variables. After use, clear credentials in that shell with `$env:ANTHROPIC_API_KEY = $null` or close it. Do not commit secrets. The runner does not enable billing or query a remaining quota balance.

## Live samples and full runs

Only run with authorization and verified provider headroom. Each sample uses case 1 of each dataset and up to five provider requests, including one approval follow-up.

```powershell
python evaluation/workflow_sample.py --live-sample --provider gemini
python evaluation/workflow_sample.py --live-sample --provider claude
```

After reviewing sample quality, use one command per authorized provider. Each output directory must be new. Lower the RPM if your project limit is lower.

```powershell
python evaluation/workflow_sample.py --live-full --provider gemini --budget 120 --rpm 14 --output evaluation/gemini-final
python evaluation/workflow_sample.py --live-full --provider claude --budget 120 --rpm 14 --output evaluation/claude-final
```

| Workflow | Primary cases | Expected provider requests |
| --- | ---: | ---: |
| Knowledge retrieval and answer or abstention | 25 | Up to 25 |
| Inbox classification and reply | 30 | Up to 25, five high-risk acknowledgments are local |
| Scope extraction | 25 | 25 |
| Feasibility | Same Scope cases | 20 if one feature per in-scope case, five deferred |
| Approval, estimate, rendering | Same Scope cases | 0 |
| Natural-language comparison | Same Scope cases | 25 |

Plan for 120 physical attempts per provider, or 240 across both runs. This is a cap, not a guarantee of completion. Retrieval failures and abstentions can reduce usage. Extra extracted requirements, retries and interrupted cases can consume additional budget. The cap is specific to one run directory. It cannot limit other applications sharing a key. A project daily or token quota must be checked separately. The default cadence is 14 requests per minute. Allow at least 8.5 minutes per 120 attempts plus latency.

## Recovery and reporting

```powershell
python evaluation/workflow_sample.py --live-full --provider gemini --budget 120 --rpm 14 --resume evaluation/gemini-final
python evaluation/workflow_sample.py --live-full --provider claude --budget 120 --rpm 14 --resume evaluation/claude-final
```

The run's progress.sqlite3 is authoritative. A ticket is committed before each provider transport attempt, even if the response is lost. Completed cases, including failed quality checks, are skipped on resume. Interrupted cases restart from the first step and earlier attempts still count. Reuse the same mode, provider, model, RPM and dataset hashes. The runner pauses for authentication errors, rate limits, exhausted budget, service outages and connection errors. After HTTP 429 allow the provider cooldown or quota reset before resuming. With separate authorization only, a higher cumulative cap can be set using --extend-budget plus --resume and the new --budget. Never create a new run to reset the counter for a partially completed benchmark.

Each event is checkpointed immediately. events.jsonl is regenerated from SQLite on exit or resume. Filter to event=result for one record per completed case, event=attempt for billable-attempt budgeting, event=http for transport statuses and event=interrupted for incomplete work. Do not sum duplicate SDK usage snapshots on route records. Provider costs depend on returned usage, provider pricing and billing tier. Missing usage is unknown. Treat reports as private because retrieved documentation and draft text may be recorded.

```powershell
$events = Get-Content evaluation/gemini-final/events.jsonl | ForEach-Object { $_ | ConvertFrom-Json }
$events | Where-Object event -eq 'result' | Group-Object task,passed
$events | Where-Object event -eq 'attempt' | Measure-Object
```

Exit 0 indicates complete workflow checks, 1 indicates a completed run with failed checks, and 2 indicates an incomplete run or invalid arguments. Scores measure grounding, expected abstentions, risk routing, saved drafts, scope classifications, estimates, approvals, detected changes and baseline preservation. The member-import live case additionally requires opening the tool, choosing the file, beginning import and confirmation. Exact synthetic reference matches are recorded separately from live grounding. Check response quality manually before reporting a model comparison.
