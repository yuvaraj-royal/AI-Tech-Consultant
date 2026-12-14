# AI Tech Consultant dashboard

React, Vite, Tailwind CSS and Lucide power three connected workspaces. Keep the existing
backend services running on localhost while using the dashboard. Vite proxies requests
on the same origin, so the APIs need no CORS changes.

| Workspace | Vite proxy | Backend |
| --- | --- | --- |
| Knowledge Chat | /api/knowledge | http://127.0.0.1:8000 |
| Inbox Agent | /api/inbox | http://127.0.0.1:8001 |
| Meeting to Scope | /api/scope | http://127.0.0.1:8002 |

## Windows PowerShell

From the repository root:

```powershell
Set-Location .\frontend
npm.cmd ci
npm.cmd test
npm.cmd run build
npm.cmd run dev -- --port 5173
```

Open http://127.0.0.1:5173. The port is strict, so Vite reports a conflict if another process is already listening.
The bundled build can also be checked with npm.cmd run preview. A production host must provide the same
three proxy routes and strip each prefix.

- **Knowledge Chat** sends questions to Task 1, shows its answer or retrieval-only results, links sources and previews screenshots. Escalations show the backend record reference when available. Ingestion status refreshes periodically.
- **Inbox Agent** shows current classification, draft versions, reviews, simulated send actions and category eligibility. Generating a draft can trigger autonomous simulation when the backend reports it as eligible.
- **Meeting to Scope** creates projects from pasted or uploaded text, displays proposal versions, and compares follow-up transcripts against the approved baseline.

Model credentials and data stay on the backend. The browser chat transcript lasts for the current page session. The dashboard exposes local workflow controls and assumes a trusted local operator.
