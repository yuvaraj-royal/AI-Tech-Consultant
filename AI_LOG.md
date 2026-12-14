# AI assistance log

I used Codex for implementation, debugging and test design. These are five excerpts from actual project prompts, with the decisions they informed.

1. **“Do not fabricate AI-generated answers when Claude is unavailable.”** The API distinguishes retrieval from generation. A missing key can still return excerpts. Unsupported questions go to review.
2. **“Cache descriptions using image content hashes to avoid duplicate API calls.”** The image pipeline uses content hashes and a versioned provider/model cache. An empty image result is recorded separately.
3. **“After 20 consecutive qualifying emails, mark the category eligible for autonomous simulated sending.”** Eligibility is per category. Edits and rejections reset progress. Tests cover high-risk routing, duplicate sends and human review.
4. **“Investigate incorrectly excluded requirements and distinguish project constraints from product features.”** An estimated-cost request had been treated as a feature. Planning conditions now appear separately, and unresolved evidence is distinguished from an explicit exclusion.
5. **“Verify that the evaluation measures actual end-to-end application workflows, not just standalone model responses.”** The workflow runner checks saved drafts, proposal approval and follow-up comparisons. Scripted and live evidence are reported separately.

## Corrections after review

- A generated answer recommended a free account for a paid-plan question. The retrieval strategy was revised to prioritize one-time and recurring pricing guides while retaining the original relevance cutoff.
- An early Inbox draft passed citation checks but omitted upload and confirmation. The revised workflow checks all four import stages. Only the offline replay has validated the fix.
- The first request counter covered HTTPX but missed the installed Claude SDK’s HTTPX2 transport. A network-blocked test caught the gap. Both transports now reserve a request before sending.

I did not use passing mock tests as evidence of live Claude quality. The [evaluation report](EVALS.md) records what was actually measured.
