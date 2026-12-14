"""FastAPI application for the simulated Brilliant Directories inbox."""

from contextlib import asynccontextmanager
import os
from pathlib import Path
import sqlite3
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
import httpx

from models import (
    Category, CategoryEvent, CategoryStats, Detail, DraftResult, Email, InboxItem,
    Review, SendRequest, SimulatedSend,
)
from storage import Conflict, Inbox, MissingEmail
from workflow import (
    ACKNOWLEDGMENT, Knowledge, RateLimited, UpstreamUnavailable, classify, grounded_reply, open_provider,
    member_import_walkthrough,
)


ROOT = Path(__file__).resolve().parent


def seed_inbox(inbox):
    rows = (ROOT / "synthetic_emails.txt").read_text(encoding="utf-8-sig").splitlines()
    inbox.seed([
        (f"demo-{i:03}", Email(sender=f"customer{i:02}@inbox.example",
                               subject=subject, body=body))
        for i, row in enumerate(rows, 1) if row.strip()
        for subject, body in [row.split("|", 1)]
    ])


def create_app(*, db_path=None, transport=None, provider_factory=open_provider, seed=None):
    @asynccontextmanager
    async def lifespan(app):
        database = db_path or Path(os.getenv("INBOX_DB", str(ROOT / "data" / "inbox.sqlite3")))
        app.state.inbox = Inbox(database)
        enabled = seed if seed is not None else os.getenv("INBOX_SEED_SYNTHETIC", "1") == "1"
        if enabled:
            seed_inbox(app.state.inbox)
        max_distance = float(os.getenv("INBOX_MAX_DISTANCE", "0.65"))
        if not 0 <= max_distance <= 2:
            raise ValueError("INBOX_MAX_DISTANCE must be between 0 and 2")
        app.state.max_distance = max_distance
        app.state.autonomous_enabled = os.getenv("INBOX_AUTO_SIMULATE", "1") == "1"
        app.state.task1_url = os.getenv("TASK1_URL", "http://127.0.0.1:8000").rstrip("/")
        with httpx.Client(base_url=app.state.task1_url, timeout=45, follow_redirects=False,
                          trust_env=False, transport=transport) as http, provider_factory() as provider:
            app.state.knowledge = Knowledge(http)
            app.state.provider = provider
            yield

    app = FastAPI(title="AI Inbox Agent", lifespan=lifespan)

    @app.exception_handler(MissingEmail)
    async def missing(request, exc):
        return JSONResponse(status_code=404, content={"detail": {"code": "email_not_found"}})

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return JSONResponse(status_code=409, content={"detail": {"code": "workflow_conflict"}})

    @app.exception_handler(sqlite3.Error)
    async def database_error(request, exc):
        return JSONResponse(status_code=503, content={"detail": {"code": "inbox_unavailable"}})

    @app.get("/health")
    def health():
        return {"status": "ok", "sending": "simulated"}

    @app.get("/categories/stats", response_model=list[CategoryStats])
    def category_stats(request: Request):
        return request.app.state.inbox.category_stats(request.app.state.autonomous_enabled)

    @app.get("/categories/{category}/audit", response_model=list[CategoryEvent])
    def category_audit(category: Category, request: Request,
                       limit: Annotated[int, Query(ge=1, le=100)] = 25,
                       offset: Annotated[int, Query(ge=0)] = 0):
        return request.app.state.inbox.category_audit(category, limit, offset)

    @app.get("/inbox", response_model=list[InboxItem])
    def list_inbox(request: Request, limit: Annotated[int, Query(ge=1, le=100)] = 25,
                   offset: Annotated[int, Query(ge=0)] = 0):
        return request.app.state.inbox.list(limit, offset)

    @app.post("/inbox", response_model=InboxItem, status_code=201)
    def add_email(email: Email, request: Request):
        return request.app.state.inbox.add(email)

    @app.get("/inbox/{email_id}", response_model=Detail)
    def get_email(email_id: int, request: Request):
        return request.app.state.inbox.detail(email_id)

    @app.post("/inbox/{email_id}/classify", response_model=InboxItem)
    def classify_email(email_id: int, request: Request):
        return request.app.state.inbox.classify(email_id, classify)

    @app.post("/inbox/{email_id}/drafts", response_model=DraftResult)
    def generate_draft(email_id: int, request: Request):
        state = request.app.state
        snapshot = state.inbox.classify(email_id, classify)
        if snapshot["status"] in {"approved", "simulated_sent"}:
            raise Conflict
        if snapshot["classification"]["risk"] == "high":
            draft, _ = state.inbox.save_generation(
                snapshot, ACKNOWLEDGMENT, "acknowledgment",
                autonomous=state.autonomous_enabled, reason="high_risk",
            )
            return DraftResult(status="needs_review", reason="high_risk", draft=draft)
        question = f'{snapshot["subject"]}\n\n{snapshot["body"]}'[:2000]
        try:
            result = state.knowledge.query(question, retrieve_only=state.provider is not None)
        except RateLimited as exc:
            raise HTTPException(429, detail={"code": "knowledge_rate_limited"},
                                headers={"Retry-After": str(exc.retry_after)}) from None
        except UpstreamUnavailable:
            raise HTTPException(503, detail={"code": "knowledge_unavailable"}) from None
        body, citations, reason = grounded_reply(question, result, state.provider, state.max_distance)
        draft, sent = state.inbox.save_generation(
            snapshot, body, "grounded", citations,
            autonomous=state.autonomous_enabled and not member_import_walkthrough(question), reason=reason,
        )
        return DraftResult(status="simulated_sent" if sent else "needs_review", draft=draft, reason=reason)

    @app.post("/inbox/{email_id}/review", response_model=InboxItem)
    def review_draft(email_id: int, review: Review, request: Request):
        return request.app.state.inbox.review(email_id, review)

    @app.post("/inbox/{email_id}/simulate-send", response_model=SimulatedSend)
    def simulate_send(email_id: int, body: SendRequest, request: Request):
        request.app.state.inbox.simulate_send(email_id, body.version)
        return SimulatedSend(status="simulated_sent", email_id=email_id, version=body.version)

    return app


app = create_app()
