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
- [ ] Screenshot audit: the 1,559-article snapshot has 6,350 image references; one untrusted origin and 63 trusted references were filtered. There are 6,110 candidate URLs, but byte-level uniqueness is unknown without fetching the images. Chroma retains eight existing image vectors (none matched current snapshot/model source IDs); SQLite has eight cached descriptions with unknown source matches and zero empty markers. No vision calls were made. Confirm project quota before setting a positive image limit or daily budget.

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
