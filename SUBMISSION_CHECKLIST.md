# Business Labs submission checklist

## Completed in the workspace

- [x] Reviewed the available original task prompts, current implementation and recorded results.
- [x] Prepared [README](README.md), [design](DESIGN.md), [evaluations](EVALS.md) and [AI log](AI_LOG.md).
- [x] Added isolated dependency setup, launcher, shutdown script and blank credential templates.
- [x] Preserved the dashboard, original databases, existing index and evaluation datasets.
- [x] Separated offline tests, live observations, retries and the unmeasured Claude comparison.
- [x] Kept model credentials, raw results, application databases and generated dependencies out of the submission file set.

## Verification completed 2026-12-14

- [x] Enabled Task 1 daily website ingestion at 02:00 UTC, capped at five pages per run, with pruning off. The running API reported its next run as 2026-12-15 02:00 UTC. Existing ingestion tests passed; no production crawl was forced.
- [x] Verified one-command startup on isolated ports: all three backend health checks and the Vite dashboard returned healthy. Task 1 state and Task 2/3 databases used temporary paths; the existing index was read only.
- [x] Demonstrated autonomy in a temporary Inbox database with mocked Task 1 evidence: 20 approved, unmodified simulated sends made the category eligible; the next grounded draft was simulated as sent. A refund email remained in review and its send attempt returned HTTP 409.
- [x] Regression results: Task 1 47/47, Task 2 22/22, Task 3 12/12, evaluation runner 6/6, frontend 8/8 (95 distinct tests); frontend production build passed.
- [x] Added screenshot metadata capture, decorative/context filters, SHA-256 deduplication, indexed Gemini batches with per-source mappings, resumable checkpoints, and an atomic UTC-day API request cap.
- [ ] Screenshot audit: the 1,559-article snapshot has 6,350 image references; one untrusted origin and 63 trusted references were filtered. There are 6,286 trusted candidate references across 6,110 candidate URLs; byte-level uniqueness is unknown without fetching the images. Chroma has eight existing image vectors, none matching regenerated source IDs for this snapshot/model; SQLite has eight cached descriptions with unknown source matches and zero empty markers. No image requests were made during this verification; the daily vision budget is zero. The pre-existing state database predates the `filtered_images` and `image_request_usage` tables, so historical filter markers and daily request counts cannot be read. Current state initialization creates these tables. Confirm project quota before enabling screenshot processing.

## Final functional verification 2026-12-14

- [x] Launched all four services on isolated ports 29000, 29001, 29002 and 26173, with temporary Task 2/3 and Task 1 state databases. All three backend health endpoints returned `ok`, the dashboard returned HTTP 200, and the Task 1 retrieval-only query returned five citations without model generation. A clean stop-script cycle completed, and all listeners were closed. The existing Chroma collection and original databases were preserved.
- [x] Task 1 daily ingestion is scheduled for 02:00 UTC, with five pages per run and pruning disabled. The API reported its next run as 2026-12-15 02:00 UTC. Incremental-ingestion tests passed. No crawl was forced during this check.
- [x] Task 2 actual API check: a synthetic refund request produced an acknowledgment with `needs_review`; simulated sending before human approval returned HTTP 409. The isolated autonomy regression suite confirms the 20 qualifying approved and simulated sent drafts threshold. No real email was sent.
- [x] Task 3 workflow evaluation used the same 25/30/25 datasets for both scripted provider configurations: Gemini 80/80 and Claude 80/80; each run made zero provider API calls. The Task 3 cases exercise pending proposal review, approval, follow-up comparison against the approved baseline and baseline preservation. These are offline workflow checks, not live model scores.
- [x] Final local regression: Task 1 47/47, Task 2 22/22, Task 3 12/12, evaluation infrastructure 6/6 and frontend 8/8 (95 distinct tests). The production frontend build passed; setup/start/stop scripts parse successfully.
- [x] Gemini credential from Task 1 configuration was accepted by the Google models-list endpoint (HTTP 200), and `gemini-3.5-flash-lite` was listed. This non-generative check does not reveal remaining quota. No Gemini content-generation requests were made.
- [ ] Claude API credential is not configured in local environment files or the current process. No Claude request was made. Remaining Gemini quota cannot be read through the configured API, so live sampling was withheld. Full live model comparison remains pending a confirmed Gemini quota and an authorized Claude API credential; do not interpret scripted results as a model comparison.
- [ ] One initial sandboxed startup could not reach Hugging Face and Vite hit a Windows `EPERM`; an interrupted teardown also exposed a process-exit race in the stop script. The full offline-cache startup and clean stop then passed. This teardown edge case remains unmodified and should be investigated before relying on shutdown during a partial startup failure.

## Reviewer walkthrough

1. Follow [README](README.md). Verify the three health endpoints and Vite dashboard. Check the index covers the chosen question before judging retrieval.
2. With a configured provider, ask about importing members. Inspect the inline evidence and grouped article links. Without a key, inspect retrieved passages instead.
3. Open a synthetic support email. Demonstrate a draft, an edit and human review. Use a refund example to show the escalation boundary. No real email is sent.
4. Use `greenway-kickoff.txt` in Task 3. Review pending clarifications, hours and costs. Approve a demonstration version, then compare `greenway-follow-up.txt`. Confirm the baseline remains unchanged.
5. Run both offline commands in [WORKFLOWS.md](evaluation/WORKFLOWS.md). Stop launcher-managed services with `.\stop.ps1`.

## Before sharing

- [ ] Compare this package against any separately supplied official brief, portal fields, video requirements and print layout. The standalone brief was unavailable during preparation.
- [ ] Decide whether to supply an authorized snapshot separately. Never bundle the local databases or private configuration.
- [ ] Rotate the previously disclosed Gemini key if it remains active. Local `.env` files are ignored; never force-add them. Check project quota before image processing or any live run.
- [ ] If required, verify the revised Inbox response live and complete the Claude comparison. Until then, retain the limitations in EVALS.md.
- [ ] Review `git status --short --untracked-files=all`, the staged file list and the full staged diff for secrets and personal data. Commit and publish only after approval.
