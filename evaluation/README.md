# Paired evaluations

Use the [80-case application workflow runner](WORKFLOWS.md) for offline rehearsals,
live samples, capped benchmarks, Claude setup, approval checks and resuming a run.
The [earlier sample report](workflow-report.md) describes the original three-case version.

## Component fixtures

Run `python evaluation/run.py` from the project root. Each task uses its existing virtual environment. Offline runs substitute scripted SDK responses and fixed synthetic evidence, use temporary SQLite databases, disable scheduled ingestion and simulated sending, and never open the project indexes. The fixtures are fictional and make no claims about product capabilities.

| Task | Cases | Pass criteria |
| --- | ---: | --- |
| Knowledge Brain | 25 | Exact sentence and citation, or correct abstention for five unsupported questions |
| Inbox | 30 | Classification and risk routing, then cited guidance, abstention or safe acknowledgment for five high-risk emails |
| Meeting to Scope | 25 | One sourced requirement, priority, action, feasibility, inclusion and likely cost at 100 USD/hour |

Knowledge uses the first 25 support rows. Inbox includes the additional risk rows. Each supported case has a distractor and alternating citation positions. Scope creates a two-line transcript and synthetic documentation per row. The scope benchmark covers extraction through estimation. Proposal review, revision workflows and retrieval quality are outside these scores. Inbox evaluates provider selection with fixed evidence independently of the live retrieval-only setting.

## Reading results

Each run creates a new JSONL file here. Match task, case number and dataset SHA-256 across adapters. Each row records checks, overall pass, model, provider and elapsed milliseconds. Compare pass counts over the full task including errors. Inspect failed checks before interpreting differences. Timings include local application overhead. Scripted runs exercise parsing and workflow behavior with expected outputs and cannot measure model quality or speed.

## Live sample

After exporting the selected provider's key, run `python evaluation/run.py --live-sample gemini` or `python evaluation/run.py --live-sample claude`. Each runs case 1 of each task only, up to four logical requests. Task 3 first extracts requirements and then checks feasibility. A provider failure can prevent later steps. Live JSONL rows include per-call milliseconds, SDK token counts when returned, and sanitized error types and HTTP codes. Missing usage is unknown. Offline character counts include the schema where provided and scripted response text. They are only for budgeting.

## Paid run requires explicit approval

Only after approval, export both GEMINI_API_KEY and ANTHROPIC_API_KEY in the process environment and run `python evaluation/run.py --approved-paid-comparison`. Private task .env files are not loaded. Defaults are gemini-3.5-flash-lite and claude-haiku-4-5-20251001. Set GEMINI_MODEL and ANTHROPIC_MODEL to override. The flag runs both providers, up to 100 logical generation requests each before SDK retries. No live knowledge server is used. The same ordered cases, source text and scoring rules apply to both providers. Gemini uses native schema instructions and Claude receives the JSON contract in its prompt. An interrupted file is incomplete and should be excluded from comparisons.
