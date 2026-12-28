from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import JSON, CheckConstraint, Enum, ForeignKey, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, validates

from . import schemas as api


class Base(DeclarativeBase):
    type_annotation_map = {
        api.AgentStatus: Enum(api.AgentStatus, values_callable=list, create_constraint=True),
        api.UserRole: Enum(api.UserRole, values_callable=list, create_constraint=True),
        api.NetworkStatus: Enum(api.NetworkStatus, values_callable=list, create_constraint=True),
        api.WorkflowStatus: Enum(api.WorkflowStatus, values_callable=list, create_constraint=True),
        api.StageStatus: Enum(api.StageStatus, values_callable=list, create_constraint=True),
        api.Role: Enum(api.Role, values_callable=list, create_constraint=True),
        api.EventType: Enum(api.EventType, values_callable=list, create_constraint=True),
        api.ValidationStatus: Enum(api.ValidationStatus, values_callable=list, create_constraint=True),
        api.Outcome: Enum(api.Outcome, values_callable=list, create_constraint=True),
    }


def utc_now() -> datetime:
    # SQLite stores naive timestamps. All stored values represent UTC.
    return datetime.now(UTC).replace(tzinfo=None)


class Record:
    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: uuid4().hex)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class Policy:
    owner_id: Mapped[str] = mapped_column(ForeignKey("owners.id"), index=True)
    capabilities: Mapped[list[str]] = mapped_column(JSON)
    permissions: Mapped[list[str]] = mapped_column(JSON)

    @validates("permissions", "capabilities")
    def validate_policy(self, key: str, values: list[str]) -> list[str]:
        kind = api.Permission if key == "permissions" else api.Capability
        if not isinstance(values, list) or len(set(values)) != len(values):
            raise ValueError("Expected a list of distinct policy entries")
        return [kind(value).value for value in values]


class Owner(Record, Base):
    __tablename__ = "owners"
    display_name: Mapped[str]
    status: Mapped[api.AgentStatus] = mapped_column(default=api.AgentStatus.ACTIVE)


class User(Record, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(unique=True, index=True)
    full_name: Mapped[str]
    password_hash: Mapped[str]
    role: Mapped[api.UserRole] = mapped_column(default=api.UserRole.USER)
    status: Mapped[api.AgentStatus] = mapped_column(default=api.AgentStatus.ACTIVE)


class UserSession(Base):
    __tablename__ = "user_sessions"
    token_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    csrf: Mapped[str]
    expires_at: Mapped[datetime] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class EnrollmentTicket(Policy, Record, Base):
    __tablename__ = "enrollment_tickets"
    ticket_hash: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    role: Mapped[api.Role]
    expires_at: Mapped[datetime] = mapped_column(index=True)
    used_at: Mapped[datetime | None]


class Agent(Policy, Record, Base):
    __tablename__ = "agents"
    __table_args__ = (
        CheckConstraint("typeof(trust_score) = 'integer' AND trust_score BETWEEN 0 AND 100"),
        CheckConstraint("length(id)=64 AND id NOT GLOB '*[^0-9a-f]*'"),
        CheckConstraint("length(public_key)=32"),
    )
    name: Mapped[str] = mapped_column(unique=True)
    public_key: Mapped[bytes] = mapped_column(unique=True)
    status: Mapped[api.AgentStatus] = mapped_column(default=api.AgentStatus.ACTIVE)
    trust_score: Mapped[int] = mapped_column(default=50)
    last_seen: Mapped[datetime | None] = mapped_column(index=True)


class Challenge(Record, Base):
    __tablename__ = "challenges"
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    nonce_hash: Mapped[str]
    expires_at: Mapped[datetime] = mapped_column(index=True)
    used_at: Mapped[datetime | None]


class NetworkState(Base):
    __tablename__ = "network_state"
    __table_args__ = (
        CheckConstraint("id=1"),
        CheckConstraint("epoch>=0"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[api.NetworkStatus] = mapped_column(default=api.NetworkStatus.RUNNING)
    epoch: Mapped[int] = mapped_column(default=0)


class Run(Record, Base):
    __tablename__ = "runs"
    operator_id: Mapped[str]
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    case_id: Mapped[str] = mapped_column(index=True)
    dataset_version: Mapped[str]
    case_fingerprint: Mapped[str] = mapped_column(index=True)
    status: Mapped[api.WorkflowStatus] = mapped_column(index=True)
    epoch: Mapped[int]
    completed_at: Mapped[datetime | None]


class Stage(Record, Base):
    __tablename__ = "stages"
    __table_args__ = (
        UniqueConstraint("run_id", "role", "attempt"),
        CheckConstraint("attempt>0 AND version>0"),
    )
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    role: Mapped[api.Role]
    attempt: Mapped[int] = mapped_column(default=1)
    requester_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), index=True)
    assignee_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), index=True)
    status: Mapped[api.StageStatus] = mapped_column(index=True)
    version: Mapped[int] = mapped_column(default=1)
    offer_deadline: Mapped[datetime | None]
    deadline: Mapped[datetime | None] = mapped_column(index=True)
    input_artifact_id: Mapped[str | None] = mapped_column(ForeignKey("artifacts.id"), index=True)


class Artifact(Record, Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("stage_id", "idempotency_key"),
    )
    stage_id: Mapped[str] = mapped_column(ForeignKey("stages.id"), index=True)
    kind: Mapped[api.Role]
    canonical_hash: Mapped[str]
    structured_payload: Mapped[dict] = mapped_column(JSON)
    validation_status: Mapped[api.ValidationStatus] = mapped_column(default=api.ValidationStatus.UNTRUSTED)
    idempotency_key: Mapped[str]


class Validation(Record, Base):
    __tablename__ = "validations"
    artifact_id: Mapped[str] = mapped_column(ForeignKey("artifacts.id"), index=True)
    checks: Mapped[list[dict]] = mapped_column(JSON)
    passed: Mapped[bool]


class Settlement(Base):
    __tablename__ = "settlements"
    stage_id: Mapped[str] = mapped_column(ForeignKey("stages.id"), index=True, primary_key=True)
    outcome: Mapped[api.Outcome]
    trust_event_id: Mapped[str | None] = mapped_column(ForeignKey("trust_events.id"), index=True, unique=True)


class RewardEligibility(Record, Base):
    __tablename__ = "reward_eligibility"
    __table_args__ = (
        UniqueConstraint("worker_owner_id", "role", "case_fingerprint"),
    )
    worker_owner_id: Mapped[str] = mapped_column(ForeignKey("owners.id"), index=True)
    role: Mapped[api.Role]
    case_fingerprint: Mapped[str]
    stage_id: Mapped[str] = mapped_column(ForeignKey("stages.id"), index=True, unique=True)


class Rating(Record, Base):
    __tablename__ = "ratings"
    __table_args__ = (
        UniqueConstraint("stage_id", "rater_id", "ratee_id"),
        CheckConstraint("rater_id<>ratee_id"),
        CheckConstraint("score BETWEEN 1 AND 5"),
    )
    stage_id: Mapped[str] = mapped_column(ForeignKey("stages.id"), index=True)
    rater_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    ratee_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    score: Mapped[int]
    note: Mapped[str]


class Decision(Record, Base):
    __tablename__ = "decisions"
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    stage_id: Mapped[str | None] = mapped_column(ForeignKey("stages.id"), index=True)
    role: Mapped[api.Role]
    candidate_snapshot: Mapped[list[dict]] = mapped_column(JSON)
    chosen_id: Mapped[str | None] = mapped_column(ForeignKey("agents.id"), index=True)
    reason: Mapped[str]


class TrustEvent(Record, Base):
    __tablename__ = "trust_events"
    __table_args__ = (
        CheckConstraint("typeof(old_score) = 'integer' AND old_score BETWEEN 0 AND 100"),
        CheckConstraint("typeof(new_score) = 'integer' AND new_score BETWEEN 0 AND 100"),
        CheckConstraint("new_score=old_score+applied_delta"),
    )
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id"), index=True)
    old_score: Mapped[int]
    requested_delta: Mapped[int]
    applied_delta: Mapped[int]
    new_score: Mapped[int]
    evidence: Mapped[dict] = mapped_column(JSON)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"), index=True)
    stage_id: Mapped[str | None] = mapped_column(ForeignKey("stages.id"), index=True)
    reason: Mapped[str]


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[api.EventType] = mapped_column(index=True)
    actor_type: Mapped[str]
    actor_id: Mapped[str | None]
    target_id: Mapped[str | None]
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"), index=True)
    detail: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

