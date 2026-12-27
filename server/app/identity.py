from datetime import UTC, datetime, timedelta
from secrets import compare_digest, token_hex, token_urlsafe
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sdk.crypto import fingerprint, verify

from . import models as m, schemas as s
from .security import (agent_identity, audit, authorized, database, deny,
                       directory_identity, issue_token, operator, settings, throttle)

router = APIRouter()
AgentId = Annotated[str, Depends(agent_identity)]
Reader = Annotated[str, Depends(directory_identity)]
POLICIES = {
    s.Role.PLANNER: (["plan", "coordinate"], ["discover", "accept", "delegate", "read_assigned", "submit"]),
    s.Role.RESEARCH: (["research", "calculate"], ["discover", "accept", "read_assigned", "submit"]),
    s.Role.REVIEW: (["verify", "fact_check"], ["discover", "accept", "read_assigned", "submit", "rate"]),
}


class EnrollmentIssued(s.EnrollmentView):
    ticket: str


class TokenIssued(s.SessionView):
    access_token: str


class Profile(s.AgentProfile):
    owner_display_name: str
    fingerprint: s.Digest
    registered_at: datetime
    last_seen: datetime | None


class Control(s.ControlView):
    agent_status: s.AgentStatus
    stage_current: bool | None = None


class TrustEntry(s.Contract):
    id: str
    agent_id: s.Digest
    outcome: s.Outcome | None
    evidence: dict
    old_score: int
    requested_delta: int
    applied_delta: int
    new_score: int
    run_id: str | None
    stage_id: str | None
    reason: str
    created_at: datetime


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC)


def profile(session: Session, agent: m.Agent) -> Profile:
    owner = session.get(m.Owner, agent.owner_id)
    return Profile(agent_id=agent.id, fingerprint=agent.id, name=agent.name, owner_id=owner.id,
                   owner_display_name=owner.display_name, status=agent.status,
                   capabilities=agent.capabilities, permissions=agent.permissions,
                   trust_score=agent.trust_score, registered_at=utc(agent.created_at),
                   last_seen=utc(agent.last_seen) if agent.last_seen else None)


@router.post("/admin/owners", status_code=201, dependencies=[Depends(operator)])
def create_owner(body: s.OwnerCreate, request: Request) -> s.OwnerView:
    with database(request).transaction(write=True) as session:
        owner = m.Owner(display_name=body.display_name)
        session.add(owner)
        session.flush()
        return s.OwnerView(id=owner.id, display_name=owner.display_name, status=owner.status)


@router.get("/admin/owners", dependencies=[Depends(operator)])
def owners(request: Request) -> list[s.OwnerView]:
    with database(request).transaction() as session:
        return [s.OwnerView(id=o.id, display_name=o.display_name, status=o.status)
                for o in session.scalars(select(m.Owner).order_by(m.Owner.created_at, m.Owner.id))]


@router.post("/admin/enrollments", status_code=201, dependencies=[Depends(operator)])
def enroll(body: s.EnrollmentRequest, request: Request, response: Response) -> EnrollmentIssued:
    response.headers["Cache-Control"] = "no-store"
    capabilities, permissions = POLICIES[body.role]
    if sorted(body.capabilities) != sorted(capabilities) or sorted(body.permissions) != sorted(permissions):
        raise HTTPException(422, "Invalid role policy")
    ticket = token_urlsafe(32)
    with database(request).transaction(write=True) as session:
        owner = session.get(m.Owner, body.owner_id)
        if owner is None or owner.status != "active":
            raise HTTPException(404, "Owner unavailable")
        row = m.EnrollmentTicket(owner_id=owner.id, name=body.name, role=body.role,
                                 capabilities=capabilities, permissions=permissions,
                                 ticket_hash=fingerprint(ticket.encode()),
                                 expires_at=m.utc_now() + timedelta(seconds=settings(request).enrollment_seconds))
        session.add(row)
        session.flush()
        return EnrollmentIssued(ticket_id=row.id, ticket=ticket, expires_at=utc(row.expires_at))


@router.post("/agents/register", status_code=201)
def register(body: s.Registration, request: Request) -> Profile:
    throttle(request, "registration")
    key = bytes.fromhex(body.public_key)
    try:
        with database(request).transaction(write=True) as session:
            row = session.get(m.EnrollmentTicket, body.ticket_id)
            now = m.utc_now()
            if (row is None or row.used_at is not None or row.expires_at <= now
                    or row.name != body.name
                    or not compare_digest(row.ticket_hash, fingerprint(body.ticket.get_secret_value().encode()))
                    or session.get(m.Owner, row.owner_id).status != "active"
                    or not verify(key, body.signature, "enroll", body.ticket_id, body.public_key, body.name)):
                raise HTTPException(401, "Invalid enrollment")
            network = session.get(m.NetworkState, 1)
            if network is None or network.status != "running":
                raise HTTPException(403, "Network unavailable")
            agent = m.Agent(id=fingerprint(key), name=row.name, owner_id=row.owner_id, public_key=key,
                            capabilities=row.capabilities, permissions=row.permissions)
            row.used_at = now
            session.add(agent)
            audit(session, s.EventType.ENROLLMENT, "registered", "agent", agent.id)
            session.flush()
            return profile(session, agent)
    except IntegrityError:
        raise deny(request, "registration_conflict", 409) from None
    except HTTPException as exc:
        raise deny(request, "enrollment_denied", exc.status_code) from None


@router.post("/auth/challenge")
def challenge(body: s.ChallengeRequest, request: Request) -> s.ChallengeView:
    throttle(request, body.agent_id)
    nonce = token_hex(32)
    with database(request).transaction(write=True) as session:
        if session.get(m.Agent, body.agent_id) is not None:
            now = m.utc_now()
            session.execute(delete(m.Challenge).where(m.Challenge.expires_at <= now))
            row = m.Challenge(agent_id=body.agent_id, nonce_hash=fingerprint(bytes.fromhex(nonce)),
                              expires_at=now + timedelta(seconds=settings(request).challenge_seconds))
            session.add(row)
            session.flush()
            return s.ChallengeView(challenge_id=row.id, nonce=nonce, expires_at=utc(row.expires_at))
    raise deny(request, "unknown_challenge_subject")


@router.post("/auth/verify")
def authenticate(body: s.Verification, request: Request, response: Response) -> TokenIssued:
    response.headers["Cache-Control"] = "no-store"
    throttle(request, body.agent_id)
    with database(request).transaction(write=True) as session:
        row = session.get(m.Challenge, body.challenge_id)
        now = m.utc_now()
        if (row is not None and row.agent_id == body.agent_id and row.used_at is None
                and now < row.expires_at
                and compare_digest(row.nonce_hash, fingerprint(bytes.fromhex(body.nonce)))):
            agent = session.get(m.Agent, body.agent_id)
            if verify(agent.public_key, body.signature, "auth", body.agent_id, body.challenge_id, body.nonce):
                row.used_at = now
                token, expiry = issue_token(settings(request), agent.id)
                audit(session, s.EventType.AUTHENTICATION, "authenticated", "agent", agent.id)
                return TokenIssued(agent_id=agent.id, access_token=token, expires_at=expiry)
    raise deny(request, "challenge_verification_failed")


@router.get("/agents/me/control")
def control(request: Request, actor: AgentId, stage_id: s.Id | None = None,
            version: int | None = None) -> Control:
    with database(request).transaction() as session:
        agent = authorized(session, actor, control=True)
        network = session.get(m.NetworkState, 1)
        if network is None:
            raise HTTPException(503, "Missing persisted network state")
        stage_current = None
        if stage_id is not None:
            stage = session.get(m.Stage, stage_id)
            stage_current = False
            if (network.status == "running" and agent.status == "active" and stage is not None
                    and stage.assignee_id == actor and stage.version == version):
                run = session.get(m.Run, stage.run_id)
                deadline = stage.offer_deadline if stage.status == "offered" else stage.deadline
                stage_current = bool(run and run.status == "running" and run.epoch == network.epoch
                                     and stage.status in ("offered", "accepted")
                                     and deadline and deadline > m.utc_now())
        return Control(status=network.status, epoch=network.epoch, agent_status=agent.status,
                       stage_current=stage_current)


@router.post("/agents/heartbeat")
def heartbeat(request: Request, actor: AgentId) -> Control:
    try:
        with database(request).transaction(write=True) as session:
            agent = authorized(session, actor)
            agent.last_seen = m.utc_now()
            network = session.get(m.NetworkState, 1)
            return Control(status=network.status, epoch=network.epoch, agent_status=agent.status)
    except HTTPException as exc:
        raise deny(request, "heartbeat_denied", exc.status_code, actor) from None


@router.get("/agents/me/inbox")
def inbox(request: Request, actor: AgentId) -> list[s.StageView]:
    try:
        with database(request).transaction() as session:
            authorized(session, actor, permission=s.Permission.READ_ASSIGNED)
            stages = session.scalars(select(m.Stage).where(
                m.Stage.assignee_id == actor, m.Stage.status.in_(("offered", "accepted")))
                .order_by(m.Stage.created_at, m.Stage.id))
            return [s.StageView(id=x.id, run_id=x.run_id, role=x.role, status=x.status,
                                assignee_id=x.assignee_id, version=x.version,
                                deadline=utc(x.deadline) if x.deadline else None) for x in stages]
    except HTTPException as exc:
        raise deny(request, "inbox_denied", exc.status_code, actor) from None


@router.get("/agents")
def directory(request: Request, actor: Reader, capability: s.Capability | None = None) -> list[Profile]:
    with database(request).transaction() as session:
        if actor != "operator":
            authorized(session, actor)
        return [profile(session, a) for a in session.scalars(select(m.Agent).order_by(m.Agent.name))
                if capability is None or capability in a.capabilities]


@router.get("/agents/{agent_id}")
def get_profile(agent_id: s.Digest, request: Request, actor: Reader) -> Profile:
    with database(request).transaction() as session:
        if actor != "operator":
            authorized(session, actor)
        agent = session.get(m.Agent, agent_id)
        if agent is None:
            raise HTTPException(404, "Unknown agent")
        return profile(session, agent)


@router.get("/agents/{agent_id}/trust-history")
def trust_history(agent_id: s.Digest, request: Request, actor: Reader) -> list[TrustEntry]:
    with database(request).transaction() as session:
        if actor != "operator":
            authorized(session, actor)
        if session.get(m.Agent, agent_id) is None:
            raise HTTPException(404, "Unknown agent")
        rows = session.scalars(select(m.TrustEvent).where(m.TrustEvent.agent_id == agent_id)
                               .order_by(m.TrustEvent.created_at, m.TrustEvent.id))
        return [TrustEntry(id=x.id, agent_id=x.agent_id, outcome=x.evidence.get("outcome"),
                           evidence=x.evidence, old_score=x.old_score, requested_delta=x.requested_delta,
                           applied_delta=x.applied_delta, new_score=x.new_score, run_id=x.run_id,
                           stage_id=x.stage_id, reason=x.reason, created_at=utc(x.created_at)) for x in rows]
