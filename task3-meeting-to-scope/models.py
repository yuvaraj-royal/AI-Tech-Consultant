"""Contracts for transcript analysis, scoping, estimates and review."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Key = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,47}$")]
Transcript = Annotated[str, StringConstraints(min_length=1, max_length=16000)]
Priority = Literal["must", "should", "could"]
FeasibilityKind = Literal["native", "configuration", "custom_development", "needs_clarification"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectInput(Input):
    name: Short
    transcript: Transcript


class TranscriptInput(Input):
    transcript: Transcript


class Source(Input):
    line: int = Field(ge=1)
    quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=700)]


class Requirement(Input):
    kind: Literal["feature", "project_constraint"] = "feature"
    key: Key
    title: Short
    priority: Priority
    source: Source
    dependencies: list[Key] = Field(max_length=12)
    acceptance_criteria: list[Source] = Field(max_length=8)
    action: Literal["requirement", "modified", "removed", "out_of_scope"]


class Analysis(Input):
    requirements: list[Requirement] = Field(max_length=12)


class Citation(BaseModel):
    id: int = Field(gt=0)
    title: str
    source_url: str
    text: str
    distance: float = Field(ge=0, le=2)


class KnowledgeResult(BaseModel):
    status: Literal["retrieved", "answered", "escalation_required"]
    citations: list[Citation] = Field(max_length=5)


class FeasibilityDecision(Input):
    category: FeasibilityKind
    citation_id: int | None
    quote: Annotated[str, StringConstraints(max_length=1000)] | None


class PassageDecision(Input):
    category: FeasibilityKind
    passage_id: Annotated[int, Field(strict=True, gt=0)] | None


class Feasibility(BaseModel):
    category: Literal["native", "configuration", "custom_development", "needs_clarification", "project_constraint"]
    reason: str
    citation: Citation | None = None
    quote: str | None = None


class ScopeItem(BaseModel):
    requirement: Requirement
    feasibility: Feasibility
    included: bool
    exclusion: str | None = None


class Range(BaseModel):
    low: Decimal
    likely: Decimal
    high: Decimal


class Task(BaseModel):
    requirement_key: Key
    name: str
    hours: Range


class Estimate(BaseModel):
    currency: str
    hourly_rate: Decimal
    productive_hours_per_day: Decimal
    tasks: list[Task]
    total_hours: Range
    costs: Range
    working_days: Range
    assumptions: list[str]


class Plan(BaseModel):
    items: list[ScopeItem]
    estimate: Estimate
    proposal: str


class Project(BaseModel):
    id: int
    name: str
    transcript: str
    created_at: str
    approved_version: int | None = None


class Version(BaseModel):
    project_id: int
    version: int
    transcript: str
    plan: Plan
    created_at: str
    status: Literal["pending", "approved", "rejected"]
    feedback: str | None = None
    reviewed_at: str | None = None


class Review(Input):
    action: Literal["approve", "reject"]
    feedback: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None = None


class Change(BaseModel):
    kind: Literal["added", "modified", "removed", "out_of_scope"]
    before: Requirement | None = None
    after: Requirement | None = None
    source: Source


class Comparison(BaseModel):
    id: int
    project_id: int
    baseline_version: int
    transcript: str
    changes: list[Change]
    created_at: str
