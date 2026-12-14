"""Task 3 FastAPI entry point."""

from contextlib import asynccontextmanager
from decimal import Decimal
import os
from pathlib import Path
import re
import sqlite3
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
import httpx
from pydantic import ValidationError

from agents import (
    EstimationAgent, ProductFeasibilityAgent, ProposalReviewAgent, ScopeAgent,
    TranscriptAnalystAgent, TranscriptError,
)
from models import Comparison, Feasibility, Project, ProjectInput, Review, ScopeItem, TranscriptInput, Version
from providers import Knowledge, ProviderUnavailable, open_provider
from storage import Conflict, Missing, Store


ROOT = Path(__file__).resolve().parent


def create_app(*, db_path=None, transport=None, provider_factory=open_provider):
    @asynccontextmanager
    async def lifespan(app):
        rate = Decimal(os.getenv("SCOPE_HOURLY_RATE", "100"))
        hours_per_day = Decimal(os.getenv("SCOPE_PRODUCTIVE_HOURS_PER_DAY", "6"))
        currency = os.getenv("SCOPE_CURRENCY", "USD").upper()
        cutoff = float(os.getenv("SCOPE_MAX_DISTANCE", "0.65"))
        if (not rate.is_finite() or not 0 < rate <= 1000000 or not hours_per_day.is_finite()
                or not Decimal("0.25") <= hours_per_day <= 24 or not re.fullmatch(r"[A-Z]{3}", currency)
                or not 0 <= cutoff <= 2):
            raise ValueError("Invalid scope rate, capacity, currency, or relevance configuration")
        path = db_path or Path(os.getenv("SCOPE_DB", str(ROOT / "data" / "scope.sqlite3")))
        app.state.store = Store(path)
        address = os.getenv("TASK1_URL", "http://127.0.0.1:8000").rstrip("/")
        with httpx.Client(base_url=address, timeout=45, follow_redirects=False, trust_env=False,
                          transport=transport) as client, provider_factory() as provider:
            app.state.mode = getattr(provider, "name", "configured") if provider else "annotated_transcripts"
            app.state.analyst = TranscriptAnalystAgent(provider)
            app.state.feasibility = ProductFeasibilityAgent(Knowledge(client), provider, cutoff)
            app.state.scope = ScopeAgent()
            app.state.estimator = EstimationAgent(rate, currency, hours_per_day)
            app.state.proposal = ProposalReviewAgent()
            yield

    app = FastAPI(title="Meeting to Scope", description=(
        "Turn meeting transcripts into cited project plans, review a version, "
        "and compare later meetings against the approved baseline."
    ), lifespan=lifespan)

    @app.exception_handler(Missing)
    async def missing(request, exc):
        return JSONResponse(status_code=404, content={"detail": {"code": "not_found"}})

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return JSONResponse(status_code=409, content={"detail": {"code": "review_conflict", "message": str(exc)}})

    @app.exception_handler(ProviderUnavailable)
    async def provider_failure(request, exc):
        return JSONResponse(status_code=503, content={"detail": {"code": "analysis_provider_unavailable"}})

    @app.exception_handler(sqlite3.Error)
    async def database_failure(request, exc):
        return JSONResponse(status_code=503, content={"detail": {"code": "scope_storage_unavailable"}})

    @app.get("/health", tags=["Service"])
    def health(request: Request):
        return {"status": "ok", "analysis_mode": request.app.state.mode}

    @app.post("/projects", response_model=Project, status_code=201, tags=["Projects"])
    def create_project(body: ProjectInput, request: Request):
        """Store the original client transcript."""
        return request.app.state.store.create(body)

    @app.get("/projects", response_model=list[Project], tags=["Projects"])
    def list_projects(request: Request, limit: Annotated[int, Query(ge=1, le=50)] = 20,
                      offset: Annotated[int, Query(ge=0)] = 0):
        return request.app.state.store.projects(limit, offset)

    @app.get("/projects/{project_id}", response_model=Project, tags=["Projects"])
    def get_project(project_id: int, request: Request):
        return request.app.state.store.project(project_id)

    @app.post("/projects/{project_id}/versions", response_model=Version, status_code=201, tags=["Proposals"])
    def generate(project_id: int, request: Request, body: TranscriptInput | None = None):
        """Run all five agents and save a pending version. An optional transcript can revise the project."""
        state = request.app.state
        project = state.store.project(project_id)
        transcript = body.transcript if body else project["transcript"]
        requirements = analyze(state.analyst, transcript)
        feasibility = {
            req.key: state.feasibility.assess(req) if req.action == "requirement"
            else Feasibility(category="needs_clarification", reason="Explicitly excluded in the meeting.")
            for req in requirements
        }
        items = state.scope.build(requirements, feasibility)
        estimate = state.estimator.estimate(items)
        return state.store.save_version(project_id, transcript, state.proposal.compose(project["name"], items, estimate))

    @app.get("/projects/{project_id}/versions", response_model=list[Version], tags=["Proposals"])
    def versions(project_id: int, request: Request):
        return request.app.state.store.versions(project_id)

    @app.get("/projects/{project_id}/versions/{version}", response_model=Version, tags=["Proposals"])
    def get_version(project_id: int, version: int, request: Request):
        return request.app.state.store.version(project_id, version)

    @app.post("/projects/{project_id}/versions/{version}/review", response_model=Version, tags=["Proposals"])
    def review_version(project_id: int, version: int, body: Review, request: Request):
        """Approve or reject the latest pending proposal. Approval establishes the baseline."""
        return request.app.state.store.review(project_id, version, body)

    @app.post("/projects/{project_id}/comparisons", response_model=Comparison, status_code=201, tags=["Follow-ups"])
    def compare(project_id: int, body: TranscriptInput, request: Request):
        """Compare a follow-up meeting with the approved baseline without applying the changes."""
        state = request.app.state
        baseline = state.store.project(project_id)["approved_version"]
        if baseline is None:
            raise Conflict("Approve a proposal before comparing follow-up meetings")
        approved = [ScopeItem.model_validate(item)
                    for item in state.store.version(project_id, baseline)["plan"]["items"]]
        follow_up = analyze(state.analyst, body.transcript, approved)
        return state.store.save_comparison(
            project_id, baseline, body.transcript, state.proposal.compare(approved, follow_up),
        )

    @app.get("/projects/{project_id}/comparisons", response_model=list[Comparison], tags=["Follow-ups"])
    def comparisons(project_id: int, request: Request):
        return request.app.state.store.comparisons(project_id)

    return app


def analyze(analyst, transcript, baseline=None):
    try:
        return analyst.analyze(transcript, baseline)
    except (TranscriptError, ValidationError) as exc:
        message = str(exc) if isinstance(exc, TranscriptError) else "Invalid transcript annotations or analysis"
        raise HTTPException(422, detail={"code": "invalid_transcript", "message": message}) from None


app = create_app()
