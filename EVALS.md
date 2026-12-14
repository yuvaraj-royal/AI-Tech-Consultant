# Evaluation · Business Labs

## 1. What was measured

The evaluation separates repeatable application tests from a small live provider sample. The unchanged [support cases](evaluation/support.psv) supply 25 Knowledge questions and 30 Inbox messages. Five additional high-risk messages test acknowledgment and routing. The [Scope cases](evaluation/scope.psv) cover 25 requirements, including five explicit deferrals. A follow-up comparison is part of each Scope workflow.

### Recorded offline results

| Suite | Passed | What the result establishes |
| --- | ---: | --- |
| Knowledge Brain | 47/47 | Retrieval, grounding, ingestion, image filtering, batching, resume and request budgets |
| Inbox Agent | 22/22 | Classification, evidence checks, review and autonomy |
| Meeting to Scope | 12/12 | Provenance, planning, approval and version checks |
| Evaluation infrastructure | 6/6 | Budgets, throttling, persistence and SDK interception |
| Frontend | 8/8 | API contracts, errors and safe links |

All 95 distinct tests passed in the recorded local run. The frontend production build passed. The six infrastructure tests ran in each Python environment and are counted once.

| Scripted workflow run | Knowledge | Inbox | Scope | Provider attempts |
| --- | ---: | ---: | ---: | ---: |
| Gemini adapter | 25/25 | 30/30 | 25/25 | 0 |
| Claude adapter | 25/25 | 30/30 | 25/25 | 0 |

Each run exercised the FastAPI handlers with temporary databases, fixture evidence and scripted model output. Both recorded 25 approved baselines with comparisons that preserved the original proposal. A run interrupted after Task 1 resumed to 80 unique results. The separate component harness passed 160/160 after fixing a missing citation variable. These figures demonstrate application behavior only.

### Reproduction

From the root, run `python evaluation/workflow_sample.py --provider gemini` and repeat with `--provider claude`. Neither command requires credentials. See [workflow instructions](evaluation/WORKFLOWS.md) for the full test protocol. Raw logs, checkpoints and local records stay out of Git. The [sanitized metrics](evaluation/recorded-sample.csv) retain all seven recorded live workflow observations, including failures.

<div style="page-break-after: always"></div>

## 2. Live evidence and limits

The December 13, 2026 sample used Gemini 3.5 Flash-Lite, case 1 of each dataset and the local index. It exercised API workflows, without browser automation. The support question asked how to import members. Scope requested member search, then added password reset. The table shows the last successful observation per workflow, including targeted retries.

| Workflow | Historical checks | Elapsed | Tokens | Paid-rate equivalent |
| --- | ---: | ---: | ---: | ---: |
| Knowledge | 3/3 | 1.483 s | 1,174 | $0.000447 |
| Inbox | 4/4 | 14.910 s | 1,159 | $0.000398 |
| Scope | 9/9 | 9.676 s | 1,746 | $0.001228 |

The prior run’s cost estimate used $0.30 per million input tokens and $2.50 per million output tokens. Across all attempts, 7,425 input and 761 output tokens were recorded, equivalent to $0.00413. Two failed calls returned no usage. Actual billing is unknown.

**Quality gap.** Knowledge covered opening the import tool, choosing a file, starting import and confirming it. Inbox covered only the first stage, despite passing its original grounding checks. Neither answer matched the synthetic reference wording. After the fix, an offline replay using real indexed passages covered 4/4 stages. The new live rubric checks all four. No new live score exists for this revision.

**Scope.** A quotation mismatch initially left member search unestimated. Passage selection fixed the sample. The isolated workflow returned a cited native feature, a $400 likely estimate, HTTP 409 before approval, and HTTP 201 for the comparison after approval. Only password reset was added. Version 1 stayed unchanged.

**Screenshot coverage audit (December 14, 2026).** The local 1,559-article snapshot contains 6,350 image references: one untrusted origin was rejected, and 63 trusted references were filtered by current filename/context rules. The remaining 6,286 source references collapse to 6,110 candidate URLs. These are candidates, not confirmed unique screenshots: the snapshot contains no image bytes or HTML dimensions/alt metadata, and no mass download was performed to compute content hashes. Chroma retains eight existing image vectors; none match source IDs regenerated from the current snapshot/model version. SQLite has eight cached descriptions with unknown source matches and zero filtered-empty markers. No screenshot processing or vision requests were run in this audit, and the daily API budget remains zero. Exact unique instructional-image coverage is therefore not yet measurable.

**Failures and pending work.** Ten of twelve workflow requests returned 200. One connection failed and one request returned 503. Earlier, separate probes saw 429 on Gemini 3.8 Flash and 400 for a complex schema. No full live benchmark or live Claude comparison has run. Confirm credentials, quota and authorization before budgeting about 120 attempts per provider. One case per task cannot establish comparative accuracy or latency.
