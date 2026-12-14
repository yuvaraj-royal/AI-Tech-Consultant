# AI-Tech Consultant · Business Labs

A local support and project-planning dashboard for Brilliant Directories. Ask a question, review a cited email draft, or turn a meeting into an estimated proposal and compare a follow-up against its approved baseline.

React and Vite (5173) proxy three FastAPI services. Knowledge Brain (8000) owns the Chroma index. Inbox Agent (8001) and Meeting to Scope (8002) query it over HTTP. Each service keeps separate SQLite records. Email delivery is simulated.

## Windows quick start

Use PowerShell, 64-bit Python 3.12 on PATH, Node.js 22 with npm, and internet access for packages and the first MiniLM download. Run from the repository root. For a small first-run index from the public support site, use

```powershell
.\setup.ps1 -FetchArticles 5
.\start.ps1
```

Open **http://127.0.0.1:5173**. Each backend exposes `/docs` and `/health`. Stop these four processes with `.\stop.ps1`. If script execution is restricted, invoke each with `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\script.ps1`, substituting the filename and arguments.

**Existing data:** Use `.\setup.ps1` alone with a restored index, or `.\setup.ps1 -BuildIndex` with a local article snapshot. Setup preserves existing indexes and private configuration. Five articles provide limited coverage. See [index recovery](DESIGN.md#2-knowledge-and-image-evidence) for a full rebuild.

**No key required:** The templates enable retrieval, manual review and annotated meeting examples in `task3-meeting-to-scope/examples`. For generated answers, drafts and natural transcripts, set `LLM_PROVIDER=gemini` and `GEMINI_API_KEY`, or `LLM_PROVIDER=claude` and `ANTHROPIC_API_KEY`, in each service’s local `.env`. Restart after editing. Provider calls may incur charges.

[Design](DESIGN.md) · [Evaluation](EVALS.md) · [AI log](AI_LOG.md) · [Submission checklist](SUBMISSION_CHECKLIST.md)
