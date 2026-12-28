from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class AgentStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class UserRole(StrEnum):
    USER = "user"
    ADMIN = "admin"


class Capability(StrEnum):
    PLAN = "plan"
    COORDINATE = "coordinate"
    RESEARCH = "research"
    CALCULATE = "calculate"
    VERIFY = "verify"
    FACT_CHECK = "fact_check"


class Permission(StrEnum):
    DISCOVER = "discover"
    ACCEPT = "accept"
    DELEGATE = "delegate"
    READ_ASSIGNED = "read_assigned"
    SUBMIT = "submit"
    RATE = "rate"


class NetworkStatus(StrEnum):
    RUNNING = "running"
    STOPPED = "stopped"


class WorkflowStatus(StrEnum):
    CREATED = "created"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StageStatus(StrEnum):
    PENDING = "pending"
    OFFERED = "offered"
    ACCEPTED = "accepted"
    SUBMITTED = "submitted"
    VALIDATED = "validated"
    REJECTED = "rejected"
    EXPIRED = "expired"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"


class Role(StrEnum):
    PLANNER = "planner"
    RESEARCH = "research"
    REVIEW = "review"


class EventType(StrEnum):
    ENROLLMENT = "enrollment"
    AUTHENTICATION = "authentication"
    DENIAL = "denial"
    HEARTBEAT = "heartbeat"
    DISCOVERY = "discovery"
    RUN = "run"
    STAGE = "stage"
    SUBMISSION = "submission"
    VALIDATION = "validation"
    SETTLEMENT = "settlement"
    RATING = "rating"
    TRUST = "trust"
    CONTROL = "control"


class ValidationStatus(StrEnum):
    UNTRUSTED = "untrusted"
    VALIDATED = "validated"
    REJECTED = "rejected"


class Outcome(StrEnum):
    VALID = "valid"
    INVALID = "invalid"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


Id = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Name = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^\S[^\r\n]*$")]
Percentage = Annotated[str, Field(pattern=r"^(100\.00|[0-9]{1,2}\.[0-9]{2})$")]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False, hide_input_in_errors=True)


class OwnerCreate(Contract):
    display_name: Name


class OwnerView(OwnerCreate):
    id: Id
    status: AgentStatus


class EnrollmentRequest(Contract):
    owner_id: Id
    name: Name
    role: Role
    capabilities: list[Capability] = Field(min_length=1, max_length=6)
    permissions: list[Permission] = Field(min_length=1, max_length=6)


class EnrollmentView(Contract):
    ticket_id: Id
    expires_at: datetime


class Registration(Contract):
    ticket_id: Id
    ticket: SecretStr = Field(min_length=1, max_length=256, exclude=True)
    name: Name
    public_key: Digest
    signature: str = Field(pattern=r"^[a-f0-9]{128}$")


class AgentProfile(Contract):
    agent_id: Digest
    name: Name
    owner_id: Id
    capabilities: list[Capability]
    permissions: list[Permission]
    status: AgentStatus
    trust_score: int = Field(ge=0, le=100)


class ChallengeRequest(Contract):
    agent_id: Digest


class ChallengeView(Contract):
    challenge_id: Id
    nonce: Digest
    expires_at: datetime


class Verification(ChallengeRequest):
    challenge_id: Id
    nonce: Digest
    signature: str = Field(pattern=r"^[a-f0-9]{128}$")


class SessionView(ChallengeRequest):
    expires_at: datetime


class ControlView(Contract):
    status: NetworkStatus
    epoch: int


class RunCreate(Contract):
    case_id: Id
    dataset_version: Id


class RunView(RunCreate):
    id: Id
    status: WorkflowStatus
    epoch: int


class Delegate(Contract):
    role: Literal["research", "review"]


class Candidate(ChallengeRequest):
    trust_score: int = Field(ge=0, le=100)
    eligible: bool
    reasons: list[str]


class Accept(Contract):
    version: int = Field(strict=True, ge=1)


OllamaModel = Literal["qwen3:4b", "qwen3:8b"]


class WorkflowPlan(Contract):
    case_id: Id
    stages: tuple[Literal["research"], Literal["review"]]
    focus_company_id: Id


class InferenceAttempt(Contract):
    outcome: Literal["accepted", "invalid_output", "output_limit", "timeout", "unavailable", "http_error"]
    elapsed_ms: int = Field(strict=True, ge=0, le=600_000)
    load_ms: int | None = Field(default=None, strict=True, ge=0, le=600_000)


class StageView(Accept):
    id: Id
    run_id: Id
    role: Role
    status: StageStatus
    assignee_id: Digest | None
    deadline: datetime | None
    attempt: int = 1


class ResearchRow(Contract):
    company_id: Id
    capacity_mw: int = Field(strict=True, gt=0)
    energy_mwh: int = Field(strict=True, ge=0)
    hours: int = Field(strict=True, gt=0)
    capacity_factor_pct: Percentage
    source_id: Id


class Research(Contract):
    case_id: Id
    rows: list[ResearchRow] = Field(min_length=5, max_length=5)


class Check(Contract):
    company_id: Id
    field: Id
    passed: bool = Field(strict=True)
    reason: str = Field(max_length=256)


class Review(Contract):
    research_artifact_id: Id
    artifact_sha256: Digest
    verdict: Literal["accept", "reject"]
    checks: list[Check] = Field(min_length=5, max_length=100)


class Summary(Contract):
    research_artifact_id: Id
    review_artifact_id: Id
    top_company_id: Id
    capacity_factor_pct: Percentage


class Progress(Contract):
    step: Literal["planning", "extraction", "verification"]
    mode: Literal["deterministic", "llm"]
    phase: Literal["started", "finished"] = "finished"
    model: OllamaModel | None = None
    attempts: list[InferenceAttempt] = Field(default_factory=list, max_length=2)
    plan: WorkflowPlan | None = None
    draft: Research | Review | None = None


class ExecutionFailure(Accept):
    reason: Literal["AGENT_EXECUTION_FAILURE", "MALFORMED_OUTPUT", "MODEL_OUTPUT_FAILURE", "MODEL_INFRASTRUCTURE_FAILURE"]
    model: OllamaModel | None = None
    attempts: list[InferenceAttempt] = Field(default_factory=list, max_length=2)


class Submission(Accept):
    idempotency_key: Id
    payload: Research | Review | Summary


class RatingRequest(Contract):
    ratee_id: Digest
    score: int = Field(strict=True, ge=1, le=5)
    note: str = Field(default="", max_length=500)


class ControlRequest(Contract):
    reason: str = Field(min_length=1, max_length=256)


class Health(Contract):
    status: Literal["ok"]
    database: Literal["available"]


class Error(Contract):
    code: str
    message: str
