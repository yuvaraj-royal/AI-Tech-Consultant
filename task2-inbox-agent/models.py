"""Task 2 request, response, and evidence models."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, field_validator, model_validator


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]
Category = Literal["billing", "legal", "security", "complaint", "members", "payments",
                   "design", "domains", "email", "setup", "general"]
RiskFlag = Literal["refund", "legal", "security", "complaint"]


class Email(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sender: Annotated[str, StringConstraints(
        strip_whitespace=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    )]
    subject: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    body: Annotated[str, StringConstraints(min_length=1, max_length=12000)]

    @field_validator("subject", "body")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("Email text cannot be blank")
        return value


class Classification(BaseModel):
    category: Category
    urgency: Literal["low", "normal", "high"]
    risk: Literal["low", "medium", "high"]
    flags: list[RiskFlag]


class InboxItem(Email):
    id: int
    created_at: str
    status: Literal["new", "classified", "needs_review", "approved", "rejected", "simulated_sent"]
    classification: Classification | None
    draft_version: int
    approval_blocked: bool


class Citation(BaseModel):
    id: int = Field(gt=0)
    title: str
    source_url: HttpUrl
    text: str
    distance: float = Field(ge=0, le=2)
    image_url: HttpUrl | None = None


class Draft(BaseModel):
    version: int
    body: str
    kind: Literal["grounded", "acknowledgment", "manual"]
    citations: list[Citation]
    created_at: str


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=0)
    action: Literal["approve", "edit", "reject"]
    body: Text | None = None
    feedback: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None = None

    @model_validator(mode="after")
    def validate_edit(self):
        if (self.action == "edit") != (self.body is not None):
            raise ValueError("Supply body only for an edit")
        return self


class ReviewRecord(BaseModel):
    version: int
    action: Literal["approve", "edit", "reject"]
    feedback: str | None
    created_at: str


class Detail(InboxItem):
    drafts: list[Draft]
    reviews: list[ReviewRecord]


class DraftResult(BaseModel):
    status: Literal["needs_review", "simulated_sent"]
    draft: Draft | None = None
    reason: Literal["high_risk", "insufficient_evidence", "provider_unavailable"] | None = None


class SendRequest(BaseModel):
    version: int = Field(gt=0)


class SimulatedSend(BaseModel):
    status: Literal["simulated_sent"]
    email_id: int
    version: int


class CategoryStats(BaseModel):
    category: Category
    streak: int
    eligible: bool
    threshold: int
    autonomous_enabled: bool


class CategoryEvent(BaseModel):
    email_id: int
    version: int
    event: Literal["qualifying_send", "reset", "autonomous_send", "autonomy_blocked"]
    reason: str
    streak: int
    eligible: bool
    created_at: str
