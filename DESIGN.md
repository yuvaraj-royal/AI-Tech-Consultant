# AI-Tech Consultant · Design

## 1. Application boundaries

One support question can appear in chat, an incoming email and a client meeting. All three paths should refer to the same documentation. Knowledge Brain therefore owns the only product index. Inbox and Scope call its HTTP API instead of reading Chroma files or creating their own embeddings.

| Component | Primary responsibility | Persistent state |
| --- | --- | --- |
| React, Vite and Tailwind | Chat, review queues, proposals and comparisons | Service responses in UI state |
| Knowledge Brain | Retrieval, answer validation and escalation | Chroma and knowledge_brain.sqlite3 |
| Inbox Agent | Risk classification, drafting and review | inbox.sqlite3 |
| Meeting to Scope | Requirements, estimates and approval | scope.sqlite3 |

Vite forwards the three paths under `/api` to loopback ports 8000–8002. FastAPI validates each request and response with Pydantic. A UI source links to an article and retains separate passage numbers when multiple chunks share a URL. This keeps the reference list short without losing the evidence for a particular step.

A chat question goes to `POST /query`. For local provider selection, Inbox sends the subject and body with `retrieve_only=true`. Scope requests excerpts for each feature. Neither requires a second model to rewrite the evidence before using it. If Inbox has no provider, it can reuse a verified Task 1 answer. Excerpts alone require manual drafting.

**Failure boundaries.** An unavailable index yields HTTP 503. Weak evidence can yield HTTP 200 with an escalation. Clients must examine the workflow status. A healthy server does not establish that the provider key has quota. Separate service databases keep review transactions local, at the cost of cross-service latency and no distributed transaction.

The application is intended for a local demonstration. Loopback binding reduces exposure, but the services have no production identity system or tenant isolation. Do not publish the development servers or use real customer data without access controls, retention rules and an appropriate provider agreement.

<div style="page-break-after: always"></div>

## 2. Knowledge and image evidence

The scraper reads the support sitemap, filters article URLs, respects crawl restrictions and saves article and failure checkpoints. Text is split into windows of up to 120 words with 20 words of overlap. The splitter prefers nearby sentence or line boundaries. The encoder embeds the title and passage using normalized `all-MiniLM-L6-v2` vectors. Chroma stores the text, title, URL, position and image metadata.

Search returns up to five passages. Some setup questions also use product terminology to find procedural guides. Expanded candidates are scored against the original question. The default maximum cosine distance is 0.65. The model selects evidence from the passing passages. Numbered selections are resolved locally, and quotations must match the cited text. Chat groups related pricing steps and adds inline references. This makes citations auditable, although a correct quotation can still be incomplete or irrelevant.

**Images.** The pipeline checks HTTPS hosts, rejects non-public addresses, pins the download destination and limits size, time and retries. Scraped alt text, dimensions, class and role metadata help filter logos, icons and tracking pixels; article instructions rank remaining candidates. SHA-256 groups identical bytes, and Gemini can describe up to eight unique images in one indexed JSON response, bounded by both batch count and total source bytes. Each description is cached by content hash and provider/model version and mapped to separate article, URL and context records. Missing/invalid batch items fail without being marked complete. A UTC-day SQLite request budget is reserved before every physical call, including application retries; the Gemini SDK retry count is one so the persisted cap is authoritative. Incomplete work resumes from the content cache and image IDs. The active default budget and image limit are zero until quota is checked.

**Index recovery.** Stop services first. Git excludes all runtime data. Use one recovery path under `task1-knowledge-brain/data`.

1. Restore a consistent backup of the entire `chroma` directory, including its segment folders. Use the matching embedding model and dependency versions. Run root `.\setup.ps1`.
2. With no index, restore `articles.json` and run root `.\setup.ps1 -BuildIndex`. Each JSON array item needs url, title, content and images. This rebuilds text only.
3. Without a snapshot, run setup, then from Task 1 run `.\.venv\Scripts\python.exe scraper.py --all` followed by `.\.venv\Scripts\python.exe vector_store.py index`. Review `data/failed_urls.json`. Website changes and failures affect coverage.

Use a fresh directory for a rebuild. Keep backups of the original stores. Restoring Chroma alone does not restore review history or image caches.

<div style="page-break-after: always"></div>

## 3. Decisions, review and storage

**Inbox.** The initial dataset contains 52 synthetic emails. Deterministic rules classify category, urgency and risk before retrieval. Refunds, legal issues, security incidents and complaints receive an acknowledgment and require human review. For ordinary questions, validated sentences are assembled into a reply with one reference per source URL. The member-import walkthrough can recover missing file selection, upload and confirmation instructions from the same eligible guide. This targeted rule depends on that article’s identity and wording.

The emails, drafts and reviews tables retain the original text and version history. A stale decision or duplicate simulated send conflicts with current state. Failed regeneration blocks approval of older text. A successful retry after failure stays under review. Per-category streaks and audit events track qualifying unedited approvals followed by simulated sends. Twenty consecutive qualifying sends establish eligibility. Edits and rejections reset the streak. The submission template disables automatic simulation. No mail transport is configured.

**Meeting to Scope.** Five roles share typed records.

1. The analyst extracts priorities, dependencies and acceptance criteria with transcript line references. Annotated examples bypass generation. Quotes and dependency keys are checked locally.
2. Feasibility retrieves documentation and classifies native, configuration, custom development or unresolved work. Custom development needs explicit technical evidence. Project constraints such as deadlines are recorded without feature estimates.
3. Scope orders dependencies and identifies deferrals, unresolved prerequisites and cycles. Unverified features remain pending clarification.
4. Estimation adds implementation and acceptance tasks. Low, likely and high hours use fixed bands. A single team, USD 100 per hour and six productive hours per day are configurable defaults. These are planning ranges.
5. Proposal review renders deliverables, constraints, exclusions, estimates and sources. SQLite stores projects, versions and comparisons. Only the latest pending version can be approved. A comparison requires an approved baseline and records changes without applying them. Storage checks the baseline again before saving.

<div style="page-break-after: always"></div>

## 4. Operations, models and trade-offs

**Model selection.** Gemini 3.5 Flash-Lite generated cited answers in the recorded sample after Gemini 3.8 Flash returned HTTP 429. This establishes availability at test time, not comparative superiority. Claude Haiku 4.5 has an adapter and scripted tests. Its live behavior remains unmeasured. Model identifiers and keys belong in service configuration. Environment variables already present in the shell can override values loaded by Uvicorn.

Gemini uses structured JSON output. Complex nested schema constraints previously produced HTTP 400. The Scope adapter simplifies the transmitted schema while retaining full local validation. Claude receives the requested JSON contract through its prompt. Provider output, article text and meeting transcripts are untrusted. Arbitrary model prose is never sufficient evidence for a grounded draft.

**Operations.** Knowledge SQLite stores escalations, indexed article state, website checkpoints, ingestion runs and vision cache entries. A file lock serializes ingestion against the same index. Content hashes prevent unchanged chunks from being embedded again. A complete authoritative snapshot is required before enabling pruning. The state store and Chroma are separate, so interruption recovery depends on checkpoints and repeatable writes.

The Windows template schedules a bounded website refresh daily at 02:00 UTC, limited to five pages per run. Pruning remains disabled so a partial sitemap or fetch failure cannot remove indexed pages. `GET /ingestion/status` reports the next run. Image processing remains disabled until the account's remaining provider quota is confirmed; set `IMAGE_INGESTION_LIMIT`, `IMAGE_DAILY_REQUEST_BUDGET` and `IMAGE_BATCH_SIZE` explicitly to resume it.

**Limits.** Local Gemini clients share a 4.1-second request clock with bounded retries on 429. The workflow evaluator separately reserves each outbound attempt against its own durable cap. Neither mechanism knows the remaining project quota. Multiple services simplify testing but increase setup work, and SQLite favors a small local workload. Fixed scoring thresholds, English rules and product-specific retrieval expansions require monitoring as documentation changes. Human review remains necessary for ambiguous evidence and commercial commitments.
