# Live workflow sample, 13 December 2026

The sample used case 1 from each existing dataset. The support question was “How can I import members?” for both services. Scope used “We must have member search.” The follow-up added password reset and kept member search unchanged. The PSV files were unchanged. No full benchmark ran.

## Evidence and checkpoints

- [Initial attempt](recorded-sample.csv) recorded 5 HTTP 200 responses. The CSV answers contained fragmented instructions. The scope quote failed validation, leaving member search unestimated. Scope passed 6/9 checks.
- [Post-fix attempt](recorded-sample.csv) recorded a Task 1 RemoteProtocolError (22.069 s), a successful Task 2 draft and a Task 3 HTTP 503 (4.514 s).
- [Targeted retries](recorded-sample.csv) recorded 4 HTTP 200 responses. Only tasks 1 and 3 were repeated.
- Count the calls on the result records only. Intermediate events contain cumulative call snapshots. The initial and corrected results are separate observations, not additional dataset cases.

The workflow sample loads real FastAPI apps with TestClient and temporary application records. Task 1 uses the real local Chroma index. Tasks 2 and 3 perform retrieval over HTTP against port 8000. Autonomy and scheduled ingestion are disabled in the sample apps. This covers the API workflows without driving the React UI. Timing includes workflow endpoints, provider calls and throttling but excludes app startup.

## Final observations including retries

| Task | Workflow checks | Duration | Input | Output | Standard USD equivalent |
| --- | ---: | ---: | ---: | ---: | ---: |
| Knowledge | 3/3 | 1.483 s | 1,131 | 43 | 0.0004468 |
| Inbox | 4/4 | 14.910 s | 1,136 | 23 | 0.0003983 |
| Scope | 9/9 | 9.676 s | 1,426 | 320 | 0.0012278 |

These are functional checks. They do not establish complete answer quality. The dataset reference for import is a synthetic sentence, “Upload the CSV in Member Import.” Neither real answer matched that wording. Task 3 matched the expected native category and estimate. The real source differs from the simulated fixture. No provider ranking is justified.

Additional manual completeness check for CSV guidance, one point per stage present in the saved response, using the [retrieved import guide](https://support.brilliantdirectories.com/support/solutions/articles/5000558475-how-to-import-members-via-csv-file). Stages are opening the import tool, choosing the CSV, beginning import, and completing confirmation. Knowledge covered 4/4. Inbox covered 1/4. This retrospective rubric is separate from the original dataset checks.

The isolated proposal was pending, then approved via the review route. Comparison before approval returned 409 as expected. The follow-up comparison returned 201, referenced version 1, and contained exactly one addition. Reloading the baseline confirmed no mutation. No client approvals or stored versions were changed.

## Request planning

At the time of this sample, run.py used fixture evidence and workflow_sample.py ran only one case per task. See the [current workflow runner](WORKFLOWS.md) for the subsequent 80-case implementation.

For a future API workflow benchmark the budget is 25 Knowledge, 25 Inbox (5 safety acknowledgements bypass generation), 25 extractions, 20 feasibility calls for the 20 in-scope features, and optionally 25 natural-language comparisons after approval of isolated proposals. These assumptions give 95 without comparisons or 120 with comparisons. Scope construction, estimates, proposal rendering, review and persistence are local. For multi-feature transcripts count one feasibility call per eligible feature. Enforce a hard physical request budget because model output can split features and the SDK can retry. At three attempts per logical call, the 120-call plan could consume 360 attempts even without extra features. At 4.1 seconds between starts, allow at least 8 minutes before additional latency for the 120-call plan. Use [AI Studio](https://aistudio.google.com/rate-limit) to check actual project headroom before any run.

[Gemini standard pricing](https://ai.google.dev/gemini-api/docs/pricing) at $0.30/M input and $2.50/M output gives $0.0020729 for the final three successful cases and $0.00413 for all observed usage (7,425 input, 761 output). Failed calls had no returned usage. Free-tier eligible usage is free. These are estimates, not billing records. Scaling the observed per-stage token costs to 120 calls gives about $0.05, with substantial uncertainty from using a single example per task.
