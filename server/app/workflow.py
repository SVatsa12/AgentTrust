from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from time import perf_counter_ns
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m, schemas as s
from .config import Settings
from .db import Database
from .discovery import CAPABILITY, BUSY, rank_candidates
from .identity import AgentId, Reader, utc
from .security import HumanPrincipal, authorized, database, deny, operator, operator_user, settings
from .validator import Source, digest, validate_final, validate_research, validate_review
from .trust import record, settle

router = APIRouter()


def event(session: Session, run: m.Run, kind: s.EventType, code: str, *,
          actor: str = "server", stage: m.Stage | None = None, **detail: Any) -> None:
    session.add(m.Event(run_id=run.id, kind=kind, actor_id=None if actor == "server" else actor,
                        actor_type=actor if actor in {"operator", "server"} else "agent",
                        target_id=stage.id if stage else run.id, detail={"code": code, **detail}))


def stages(session: Session, run_id: str) -> list[m.Stage]:
    return list(session.scalars(select(m.Stage).where(m.Stage.run_id == run_id)
                                .order_by(m.Stage.created_at, m.Stage.id)))


def current(session: Session, run_id: str, role: s.Role) -> m.Stage | None:
    return session.scalar(select(m.Stage).where(m.Stage.run_id == run_id, m.Stage.role == role)
                          .order_by(m.Stage.attempt.desc()).limit(1))


def recovery_events(session: Session, run_id: str) -> list[m.Event]:
    return list(session.scalars(select(m.Event).where(
        m.Event.run_id == run_id, m.Event.kind.in_(("stage", "run")),
        m.Event.detail["code"].as_string().like("RECOVERY_%"),
    ).order_by(m.Event.id)))


def recovery_deadline(history: list[m.Event]) -> datetime | None:
    return next((datetime.fromisoformat(row.detail["deadline"]) for row in history
                 if row.detail.get("code") == "RECOVERY_STARTED"), None)


def find(session: Session, model: type[m.Run] | type[m.Stage], identifier: str) -> Any:
    row = session.get(model, identifier)
    if row is None:
        raise HTTPException(404, "Resource not found")
    return row


def active(session: Session, run: m.Run) -> None:
    network = session.get(m.NetworkState, 1)
    if network is None or network.status != "running" or run.epoch != network.epoch:
        raise HTTPException(409, "Network unavailable")
    if run.status != "running":
        raise HTTPException(409, "Workflow is closed")


def terminate(session: Session, run: m.Run, reason: str, config: Settings, *, cancelled: bool = False) -> None:
    run.status = s.WorkflowStatus.CANCELLED if cancelled else s.WorkflowStatus.FAILED
    run.completed_at = m.utc_now()
    for stage in stages(session, run.id):
        if stage.status in (*BUSY, "pending"):
            stage.status = s.StageStatus.CANCELLED
            stage.version += 1
            event(session, run, s.EventType.STAGE, "STAGE_CANCELLED", stage=stage)
            settle(session, run, stage, config)
    event(session, run, s.EventType.RUN, "RUN_CANCELLED" if cancelled else "RUN_FAILED", reason=reason)
    if recovery_events(session, run.id):
        event(session, run, s.EventType.RUN, "RECOVERY_TERMINATED", reason=reason, status=run.status)


def researcher_for(session: Session, run: m.Run, role: s.Role) -> m.Agent | None:
    research = current(session, run.id, s.Role.RESEARCH) if role == s.Role.REVIEW else None
    return session.get(m.Agent, research.assignee_id) if research and research.assignee_id else None


def decide(session: Session, run: m.Run, role: s.Role, config: Settings, *,
           actor: str, stage: m.Stage | None = None, assign: bool = False,
           recovering: bool = False) -> m.Decision:
    requester = session.get(m.Agent, actor) if actor not in ("server", "operator") else None
    started = perf_counter_ns()
    candidates = rank_candidates(session, run.id, role, config.min_discovery_trust,
                                 requester, researcher_for(session, run, role), exclude_failed_owners=recovering)
    ranking_us = (perf_counter_ns() - started) // 1000
    chosen = next((x.agent_id for x in candidates if x.eligible), None)
    decision = m.Decision(run_id=run.id, stage_id=stage.id if stage else None,
                          role=role, chosen_id=chosen,
                          candidate_snapshot=[x.model_dump() for x in candidates],
                          reason="HIGHEST_TRUST_STABLE_ID" if chosen else "NO_ELIGIBLE_AGENT")
    session.add(decision)
    session.flush()
    event(session, run, s.EventType.DISCOVERY, "AGENT_DISCOVERED", actor=actor, stage=stage,
          decision_id=decision.id, capability=CAPABILITY[role], eligible=sum(x.eligible for x in candidates),
          ranking_us=ranking_us)
    if assign and chosen:
        stage.assignee_id = chosen
        stage.status = s.StageStatus.OFFERED
        stage.offer_deadline = m.utc_now() + timedelta(seconds=config.offer_seconds)
        event(session, run, s.EventType.DISCOVERY, "AGENT_SELECTED", actor=actor,
              stage=stage, decision_id=decision.id, agent_id=chosen)
        event(session, run, s.EventType.STAGE, "STAGE_OFFERED", actor=actor, stage=stage, agent_id=chosen)
    return decision


def offer(session: Session, run: m.Run, role: s.Role, config: Settings, *,
          actor: str, attempt: int = 1, artifact_id: str | None = None,
          replaces: str | None = None) -> m.Stage:
    stage = m.Stage(run_id=run.id, role=role, attempt=attempt, status="pending",
                    requester_id=None if actor in {"server", "operator"} else actor,
                    input_artifact_id=artifact_id)
    session.add(stage)
    session.flush()
    decision = decide(session, run, role, config, actor=actor, stage=stage, assign=True, recovering=replaces is not None)
    if replaces is not None:
        event(session, run, s.EventType.STAGE, "RECOVERY_REASSIGNED" if decision.chosen_id else "RECOVERY_NO_REPLACEMENT",
              stage=stage, decision_id=decision.id, role=role, attempt=attempt, agent_id=decision.chosen_id,
              input_artifact_id=artifact_id, replaces_assignment_id=replaces)
    if decision.chosen_id is None:
        terminate(session, run, "RECOVERY_NO_ELIGIBLE_REPLACEMENT" if replaces else f"NO_ELIGIBLE_{role.upper()}", config)
    return stage


def recover(session: Session, run: m.Run, failed: m.Stage, config: Settings, reason: str,
            *, detected_at: datetime | None = None, evidence: dict | None = None) -> None:
    """Replace a closed child assignment in the caller's serialized write transaction."""
    active(session, run)
    root = current(session, run.id, s.Role.PLANNER)
    latest = current(session, run.id, failed.role)
    if latest is None or latest.id != failed.id or failed.status not in ("expired", "timed_out", "rejected"):
        return
    previous = recovery_events(session, run.id)
    prior = [row for row in previous if row.detail["code"] == "RECOVERY_STARTED"]
    role_count = sum(row.detail["role"] == failed.role for row in prior)
    role_limit = config.recovery_research_limit if failed.role == s.Role.RESEARCH else config.recovery_review_limit
    now = m.utc_now()
    deadline = recovery_deadline(previous) or now + timedelta(seconds=config.recovery_seconds)
    blocked = ("RECOVERY_PLANNER_UNAVAILABLE" if root is None or root.status != "accepted" or root.assignee_id is None
               else "RECOVERY_DEADLINE_EXHAUSTED" if now >= deadline
               else "RECOVERY_BUDGET_EXHAUSTED" if role_count >= role_limit or len(prior) >= config.recovery_total_limit
               else None)
    settlement = session.get(m.Settlement, failed.id)
    details = {"role": failed.role, "reason": reason, "assignment_id": failed.id,
               "agent_id": failed.assignee_id, "status": failed.status, "attempt": failed.attempt,
               "assignment_version": failed.version,
               "detected_at": utc(detected_at or now).isoformat(),
               "trust_event_id": settlement.trust_event_id if settlement else None, "evidence": evidence or {},
               "workflow_epoch": run.epoch, "deadline": deadline.isoformat(),
               "recovery_number": len(prior) + int(blocked is None),
               "remaining_total": max(0, config.recovery_total_limit - len(prior) - int(blocked is None)),
               "remaining_role": max(0, role_limit - role_count - int(blocked is None))}
    if blocked:
        event(session, run, s.EventType.STAGE, "RECOVERY_BLOCKED", stage=failed, **details, terminal_reason=blocked)
        terminate(session, run, blocked, config)
        return
    event(session, run, s.EventType.STAGE, "RECOVERY_STARTED", stage=failed, **details)
    root.deadline = deadline
    offer(session, run, failed.role, config, actor=root.assignee_id, attempt=failed.attempt + 1,
          artifact_id=failed.input_artifact_id, replaces=failed.id)


def recover_expired(session: Session, run: m.Run, config: Settings, now: datetime) -> bool:
    deadline = recovery_deadline(recovery_events(session, run.id))
    if deadline is not None and deadline <= now:
        terminate(session, run, "RECOVERY_DEADLINE_EXHAUSTED", config)
        return True
    for stage in stages(session, run.id):
        if stage.role == s.Role.PLANNER or stage.status not in ("offered", "accepted"):
            continue
        agent = session.get(m.Agent, stage.assignee_id)
        last_seen = agent.last_seen if agent else None
        deadline = stage.deadline if stage.status == "accepted" else stage.offer_deadline
        if deadline is not None and deadline <= now:
            reason = "ASSIGNMENT_TIMEOUT" if stage.status == "accepted" else "OFFER_EXPIRED"
        elif last_seen is None or last_seen + timedelta(seconds=config.recovery_heartbeat_seconds) <= now:
            reason = "HEARTBEAT_EXPIRED"
        else:
            continue
        stage.status = s.StageStatus.TIMED_OUT if reason == "ASSIGNMENT_TIMEOUT" else s.StageStatus.EXPIRED
        stage.version += 1
        settle(session, run, stage, config)
        recover(session, run, stage, config, reason, detected_at=now,
                evidence={"last_seen": utc(last_seen).isoformat() if last_seen else None,
                          "assignment_deadline": utc(deadline).isoformat() if deadline else None})
        return True
    return False


def reap(database: Database, config: Settings) -> None:
    with database.transaction(write=True) as session:
        network = session.get(m.NetworkState, 1)
        now = m.utc_now()
        for run in session.scalars(select(m.Run).where(m.Run.status == "running")):
            if network is None or network.status != "running" or network.epoch != run.epoch:
                terminate(session, run, "NETWORK_UNAVAILABLE", config, cancelled=True)
                continue
            if config.recovery_enabled and recover_expired(session, run, config, now):
                continue
            items = stages(session, run.id)
            timed_out = [x for x in items if x.status == "accepted" and x.deadline <= now]
            if timed_out:
                expired_any = False
                for stage in timed_out:
                    if stage.role == "planner" and any(
                        child.role != "planner" and child.status in ("pending", "offered", "accepted")
                        for child in items
                    ):
                        continue
                    expired_any = True
                    stage.status = s.StageStatus.TIMED_OUT
                    stage.version += 1
                    event(session, run, s.EventType.STAGE, "STAGE_TIMED_OUT", stage=stage)
                    settle(session, run, stage, config)
                if expired_any:
                    terminate(session, run, "EXECUTION_TIMEOUT", config)
                    continue
            for stage in items:
                if stage.status == "offered" and stage.offer_deadline <= now:
                    stage.status = s.StageStatus.EXPIRED
                    stage.version += 1
                    event(session, run, s.EventType.STAGE, "STAGE_EXPIRED", stage=stage)
                    settle(session, run, stage, config)
                    session.flush()
                    offer(session, run, stage.role, config, actor=stage.requester_id or "server",
                          attempt=stage.attempt + 1, artifact_id=stage.input_artifact_id)
                    if run.status != "running":
                        break


def case_for(request: Request, run: m.Run) -> tuple[Source, ...]:
    version, cases = request.app.state.dataset
    case = cases.get(run.case_id)
    if case is None or version != run.dataset_version or case_hash(version, case) != run.case_fingerprint:
        raise HTTPException(409, "Canonical dataset changed")
    return case


def case_hash(version: str, case: tuple[Source, ...]) -> str:
    return digest({"version": version, "metric": "capacity_factor", "sources": [x.model_dump() for x in case]})


def artifact_for(session: Session, stage: m.Stage | None) -> m.Artifact | None:
    if stage is None:
        return None
    return session.scalars(select(m.Artifact).where(m.Artifact.stage_id == stage.id)).one_or_none()


def artifact_data(artifact: m.Artifact) -> dict:
    return {"id": artifact.id, "sha256": artifact.canonical_hash,
            "status": artifact.validation_status, "payload": artifact.structured_payload}


def stage_data(stage: m.Stage) -> dict:
    return s.StageView(id=stage.id, run_id=stage.run_id, role=stage.role, status=stage.status,
                       assignee_id=stage.assignee_id, version=stage.version,
                       deadline=utc(stage.deadline) if stage.deadline else None,
                       attempt=stage.attempt).model_dump()


def decision_data(decision: m.Decision) -> dict:
    return {"id": decision.id, "run_id": decision.run_id, "stage_id": decision.stage_id,
            "role": decision.role, "capability": CAPABILITY[decision.role], "chosen_id": decision.chosen_id,
            "reason": decision.reason, "created_at": utc(decision.created_at),
            "candidates": decision.candidate_snapshot}


def member(session: Session, run: m.Run, actor: str) -> None:
    if actor != "operator":
        authorized(session, actor, control=True)
        if not any(x.assignee_id == actor for x in stages(session, run.id)):
            raise HTTPException(403, "Not a participant")


def run_outcome(session: Session, run: m.Run) -> str | None:
    if run.status not in ("failed", "cancelled"):
        return None
    row = session.scalar(select(m.Event).where(m.Event.run_id == run.id, m.Event.kind == "run")
                         .order_by(m.Event.id.desc()).limit(1))
    return row.detail.get("reason") if row else None


def assigned(session: Session, stage: m.Stage, actor: str, permission: s.Permission) -> m.Run:
    authorized(session, actor, permission=permission)
    if stage.assignee_id != actor:
        raise HTTPException(403, "Not the assignee")
    run = find(session, m.Run, stage.run_id)
    active(session, run)
    if current(session, run.id, stage.role).id != stage.id:
        raise HTTPException(409, "Assignment superseded")
    return run


@contextmanager
def mutation(request: Request, actor: str) -> Iterator[Session]:
    try:
        with database(request).transaction(write=True) as session:
            yield session
    except HTTPException as exc:
        if exc.status_code == 403:
            raise deny(request, "workflow_authorization_denied", 403, actor) from None
        raise


@router.post("/runs", status_code=201)
def create_run(body: s.RunCreate, request: Request,
               principal: Annotated[HumanPrincipal, Depends(operator_user)]) -> dict:
    version, cases = request.app.state.dataset
    if body.dataset_version != version or body.case_id not in cases:
        raise HTTPException(422, "Unsupported case or dataset version")
    with database(request).transaction(write=True) as session:
        network = session.get(m.NetworkState, 1)
        if network is None or network.status != "running":
            raise HTTPException(409, "Network unavailable")
        run = m.Run(operator_id="operator", owner_user_id=principal.user_id,
                    case_id=body.case_id, dataset_version=version,
                    case_fingerprint=case_hash(version, cases[body.case_id]), epoch=network.epoch,
                    status=s.WorkflowStatus.CREATED)
        session.add(run)
        session.flush()
        event(session, run, s.EventType.RUN, "RUN_CREATED", actor="operator", case_id=run.case_id)
        run.status = s.WorkflowStatus.RUNNING
        event(session, run, s.EventType.RUN, "RUN_STARTED", actor="operator")
        offer(session, run, s.Role.PLANNER, settings(request), actor="operator")
        return {"id": run.id, "case_id": run.case_id, "status": run.status,
                "reason": run_outcome(session, run)}


@router.get("/runs/{run_id}")
def read_run(run_id: s.Id, request: Request, actor: Reader) -> dict:
    with database(request).transaction() as session:
        run = find(session, m.Run, run_id)
        member(session, run, actor)
        items = stages(session, run.id)
        outcomes = []
        for stage in items:
            if actor != "operator" and stage.assignee_id != actor:
                continue
            artifact = artifact_for(session, stage)
            if artifact is not None:
                validation = session.scalar(select(m.Validation).where(m.Validation.artifact_id == artifact.id))
                if validation is not None:
                    outcomes.append({"stage_id": stage.id, "artifact_id": artifact.id,
                                     "passed": validation.passed, "checks": validation.checks})
        return {"id": run.id, "case_id": run.case_id, "dataset_version": run.dataset_version,
                "epoch": run.epoch, "status": run.status,
                "reason": run_outcome(session, run), "validations": outcomes,
                "stages": [stage_data(x) for x in items],
                "recovery": [event_data(row) for row in recovery_events(session, run.id)] if actor == "operator" else [],
                "report": published_report(session, run)}


def planner(session: Session, run: m.Run, actor: str, permission: s.Permission) -> None:
    stage = current(session, run.id, s.Role.PLANNER)
    if stage is None or stage.assignee_id != actor:
        raise HTTPException(403, "Not the Planner")
    assigned(session, stage, actor, permission)
    if stage.status != "accepted" or stage.deadline <= m.utc_now():
        raise HTTPException(409, "Planner stage unavailable")


def dependency(session: Session, run: m.Run, role: s.Role) -> m.Artifact | None:
    if current(session, run.id, role) is not None:
        raise HTTPException(409, "Stage already created")
    if role == s.Role.RESEARCH:
        return None
    research = current(session, run.id, s.Role.RESEARCH)
    artifact = artifact_for(session, research)
    if research is None or research.status != "submitted" or artifact is None:
        raise HTTPException(409, "Research submission required")
    return artifact


@router.get("/runs/{run_id}/discovery")
def discover(run_id: s.Id, role: s.Role, request: Request, actor: AgentId) -> dict:
    if role == s.Role.PLANNER:
        raise HTTPException(422, "Unsupported child role")
    with mutation(request, actor) as session:
        run = find(session, m.Run, run_id)
        planner(session, run, actor, s.Permission.DISCOVER)
        dependency(session, run, role)
        return decision_data(decide(session, run, role, settings(request), actor=actor))


@router.post("/runs/{run_id}/delegate", status_code=201)
def delegate(run_id: s.Id, body: s.Delegate, request: Request, actor: AgentId) -> dict:
    with mutation(request, actor) as session:
        run = find(session, m.Run, run_id)
        planner(session, run, actor, s.Permission.DELEGATE)
        role = s.Role(body.role)
        artifact = dependency(session, run, role)
        return stage_data(offer(session, run, role, settings(request), actor=actor,
                                artifact_id=artifact.id if artifact else None))


@router.get("/runs/{run_id}/decisions")
def read_decisions(run_id: s.Id, request: Request, actor: Reader) -> list[dict]:
    with database(request).transaction() as session:
        member(session, find(session, m.Run, run_id), actor)
        decisions = session.scalars(select(m.Decision).where(m.Decision.run_id == run_id)
                                    .order_by(m.Decision.created_at, m.Decision.id))
        observations = session.scalars(select(m.Event).where(
            m.Event.run_id == run_id, m.Event.kind == s.EventType.DISCOVERY,
            m.Event.detail["code"].as_string() == "AGENT_DISCOVERED",
        ))
        requesters = {
            entry.detail.get("decision_id"): {
                "requester_id": entry.actor_id,
                "requester_type": entry.actor_type,
                "discovery_event_id": entry.id,
            }
            for entry in observations
        }
        unknown = {"requester_id": None, "requester_type": None, "discovery_event_id": None}
        return [decision_data(row) | requesters.get(row.id, unknown) for row in decisions]


@router.post("/stages/{stage_id}/accept")
def accept(stage_id: s.Id, body: s.Accept, request: Request, actor: AgentId) -> dict:
    with mutation(request, actor) as session:
        stage = find(session, m.Stage, stage_id)
        run = assigned(session, stage, actor, s.Permission.ACCEPT)
        if stage.status != "offered" or stage.version != body.version or stage.offer_deadline <= m.utc_now():
            raise HTTPException(409, "Offer unavailable")
        stage.status = s.StageStatus.ACCEPTED
        stage.version += 1
        stage.deadline = m.utc_now() + timedelta(seconds=settings(request).execution_seconds)
        limit = recovery_deadline(recovery_events(session, run.id))
        if limit is not None:
            stage.deadline = min(stage.deadline, limit)
            if stage.deadline <= m.utc_now():
                raise HTTPException(409, "Recovery deadline elapsed")
        elif settings(request).recovery_enabled and stage.role != s.Role.PLANNER:
            root = current(session, run.id, s.Role.PLANNER)
            if root and root.status == "accepted":
                root.deadline = max(root.deadline, stage.deadline + timedelta(seconds=settings(request).offer_seconds))
        event(session, run, s.EventType.STAGE, "STAGE_ACCEPTED", actor=actor, stage=stage)
        return stage_data(stage)


def actionable(stage: m.Stage) -> None:
    if stage.status != "accepted" or stage.deadline <= m.utc_now():
        raise HTTPException(409, "Stage unavailable")


@router.post("/stages/{stage_id}/failure")
def report_failure(stage_id: s.Id, body: s.ExecutionFailure, request: Request, actor: AgentId) -> dict:
    with mutation(request, actor) as session:
        stage = find(session, m.Stage, stage_id)
        run = assigned(session, stage, actor, s.Permission.SUBMIT)
        actionable(stage)
        if body.version != stage.version:
            raise HTTPException(409, "Stale stage version")
        evidence = body.model_dump(mode="json", exclude_none=True, exclude={"reason", "version"})
        if body.reason.startswith("MODEL_"):
            if body.model is None or not body.attempts or any(item.outcome == "accepted" for item in body.attempts):
                raise HTTPException(422, "Missing failed inference evidence")
            started = session.scalar(select(m.Event).where(
                m.Event.run_id == run.id, m.Event.target_id == stage.id,
                m.Event.detail["code"].as_string() == "INFERENCE_STARTED",
            ).order_by(m.Event.id.desc()).limit(1))
            if started is None or started.detail.get("model") != body.model:
                raise HTTPException(422, "Inference start required")
        stage.status = s.StageStatus.EXPIRED
        stage.version += 1
        config = settings(request)
        settle(session, run, stage, config)
        event(session, run, s.EventType.STAGE, "STAGE_EXECUTION_FAILED", actor=actor, stage=stage,
              reason=body.reason, evidence=evidence)
        if config.recovery_enabled and stage.role != s.Role.PLANNER and body.reason != "MODEL_INFRASTRUCTURE_FAILURE":
            recover(session, run, stage, config, body.reason, evidence=evidence)
        else:
            terminate(session, run, body.reason, config)
        return {"status": run.status}


@router.post("/stages/{stage_id}/progress")
def progress(stage_id: s.Id, body: s.Progress, request: Request, actor: AgentId) -> dict:
    with mutation(request, actor) as session:
        stage = find(session, m.Stage, stage_id)
        run = assigned(session, stage, actor, s.Permission.SUBMIT)
        actionable(stage)
        expected = {"planner": "planning", "research": "extraction", "review": "verification"}
        if body.step != expected[stage.role]:
            raise HTTPException(422, "Unsupported step or mode")
        if body.plan is not None and (stage.role != "planner" or body.plan.case_id != run.case_id
                or body.plan.focus_company_id not in {item.company_id for item in case_for(request, run)}):
            raise HTTPException(422, "Plan is outside the workflow scope")
        if body.phase == "started" and (body.mode != "llm" or body.model is None or body.attempts or body.plan or body.draft):
            raise HTTPException(422, "Invalid inference start")
        if body.phase == "finished" and body.model is not None and (
            not body.attempts
            or any(item.outcome == "accepted" for item in body.attempts[:-1])
            or (body.mode == "llm") != (body.attempts[-1].outcome == "accepted")
            or (stage.role == "planner") != (body.plan is not None)
        ):
            raise HTTPException(422, "Invalid inference result")
        if body.model is None and (body.attempts or body.draft or (stage.role == "review" and body.mode == "llm")):
            raise HTTPException(422, "Inference model required")
        if body.model is not None and body.phase == "finished" and (
            (stage.role == "planner" and body.draft is not None)
            or (stage.role == "research" and not isinstance(body.draft, s.Research))
            or (stage.role == "review" and not isinstance(body.draft, s.Review))
        ):
            raise HTTPException(422, "Invalid inference draft")
        attempts = session.scalars(select(m.Event).where(
            m.Event.run_id == run.id, m.Event.target_id == stage.id, m.Event.kind == "stage").order_by(m.Event.id))
        observed = {item.detail.get("code"): item for item in attempts}
        started = observed.get("INFERENCE_STARTED")
        code = "INFERENCE_STARTED" if body.phase == "started" else "STEP_EXECUTED"
        if code in observed and (body.phase == "finished" or started.detail.get("model") == body.model):
            return {"recorded": True}
        if body.model is not None and body.phase == "finished" and (
                started is None or started.detail.get("model") != body.model):
            raise HTTPException(422, "Inference start required")
        if body.phase == "started" and "STEP_EXECUTED" in observed:
            raise HTTPException(409, "Step already executed")
        detail = body.model_dump(mode="json", exclude_none=True, exclude={"phase"})
        if not body.attempts:
            detail.pop("attempts", None)
        event(session, run, s.EventType.STAGE, code, actor=actor, stage=stage, **detail)
        return {"recorded": True}


def validated_inputs(session: Session, run: m.Run) -> tuple[m.Artifact, m.Artifact] | None:
    research = artifact_for(session, current(session, run.id, s.Role.RESEARCH))
    review = artifact_for(session, current(session, run.id, s.Role.REVIEW))
    if research is None or review is None or any(
        x.validation_status != "validated" or digest(x.structured_payload) != x.canonical_hash
        for x in (research, review)
    ):
        return None
    if (review.structured_payload["verdict"] != "accept"
            or review.structured_payload["research_artifact_id"] != research.id
            or review.structured_payload["artifact_sha256"] != research.canonical_hash):
        return None
    return research, review


@router.get("/stages/{stage_id}/input")
def stage_input(stage_id: s.Id, request: Request, actor: AgentId) -> dict:
    with database(request).transaction() as session:
        stage = find(session, m.Stage, stage_id)
        run = assigned(session, stage, actor, s.Permission.READ_ASSIGNED)
        actionable(stage)
        result = {"case_id": run.case_id, "objective": "verified_capacity_factor"}
        execution = session.scalar(select(m.Event).where(
            m.Event.run_id == run.id, m.Event.target_id == stage.id, m.Event.kind == s.EventType.STAGE,
            m.Event.detail["code"].as_string() == "STEP_EXECUTED",
        ))
        if execution is not None:
            result["execution_recorded"] = True
            if "draft" in execution.detail:
                result["draft"] = execution.detail["draft"]
        if stage.role in (s.Role.PLANNER, s.Role.REVIEW):
            root = stage if stage.role == s.Role.PLANNER else current(session, run.id, s.Role.PLANNER)
            if root is not None:
                planning = execution if root.id == stage.id else session.scalar(select(m.Event).where(
                    m.Event.run_id == run.id, m.Event.target_id == root.id, m.Event.kind == s.EventType.STAGE,
                    m.Event.detail["code"].as_string() == "STEP_EXECUTED",
                ))
                if planning and "plan" in planning.detail:
                    result["plan"] = planning.detail["plan"]
        if stage.role in (s.Role.RESEARCH, s.Role.REVIEW):
            result["sources"] = [x.model_dump() for x in case_for(request, run)]
        if stage.role == s.Role.REVIEW:
            result["research"] = artifact_data(find_artifact(session, stage.input_artifact_id))
        if stage.role == s.Role.PLANNER:
            result["companies"] = [{"company_id": item.company_id, "name": item.name}
                                   for item in case_for(request, run)]
            inputs = validated_inputs(session, run)
            if inputs:
                result.update(research=artifact_data(inputs[0]), review=artifact_data(inputs[1]))
        return result


def find_artifact(session: Session, artifact_id: str | None) -> m.Artifact:
    artifact = session.get(m.Artifact, artifact_id) if artifact_id else None
    if artifact is None:
        raise HTTPException(409, "Missing artifact")
    return artifact


def save_validation(session: Session, run: m.Run, stage: m.Stage, artifact: m.Artifact,
                    checks: list[s.Check]) -> bool:
    passed = all(x.passed for x in checks)
    session.add(m.Validation(artifact_id=artifact.id, passed=passed,
                             checks=[x.model_dump() for x in checks]))
    artifact.validation_status = s.ValidationStatus.VALIDATED if passed else s.ValidationStatus.REJECTED
    stage.status = s.StageStatus.VALIDATED if passed else s.StageStatus.REJECTED
    stage.version += 1
    event(session, run, s.EventType.VALIDATION, "VALIDATION_PASSED" if passed else "VALIDATION_FAILED",
          stage=stage, artifact_id=artifact.id, failures=[x.reason for x in checks if not x.passed])
    if stage.attempt > 1 and any(row.target_id == stage.id and row.detail["code"] == "RECOVERY_REASSIGNED"
                                 for row in recovery_events(session, run.id)):
        event(session, run, s.EventType.STAGE, "RECOVERY_ATTEMPT_RESULT", stage=stage,
              role=stage.role, attempt=stage.attempt, agent_id=stage.assignee_id, artifact_id=artifact.id,
              passed=passed, status=stage.status)
    return passed


@router.post("/stages/{stage_id}/submit", status_code=201)
def submit(stage_id: s.Id, body: s.Submission, request: Request, actor: AgentId) -> dict:
    with mutation(request, actor) as session:
        stage = find(session, m.Stage, stage_id)
        authorized(session, actor, permission=s.Permission.SUBMIT)
        if stage.assignee_id == actor and session.get(m.Settlement, stage.id) is not None:
            record(session, stage, s.EventType.SETTLEMENT, "DUPLICATE_SETTLEMENT_PREVENTED", actor)
            session.commit()
            raise HTTPException(409, "Stage already settled")
        run = assigned(session, stage, actor, s.Permission.SUBMIT)
        config = settings(request)
        actionable(stage)
        if stage.version != body.version:
            raise HTTPException(409, "Stale stage version")
        expected = {s.Role.RESEARCH: s.Research, s.Role.REVIEW: s.Review, s.Role.PLANNER: s.Summary}
        if not isinstance(body.payload, expected[stage.role]):
            raise HTTPException(422, "Incorrect artifact kind")
        case = case_for(request, run)
        payload = body.payload.model_dump()
        if isinstance(body.payload, s.Review):
            research = find_artifact(session, stage.input_artifact_id)
            research_stage = find(session, m.Stage, research.stage_id)
            if (research_stage.run_id != run.id or research_stage.role != s.Role.RESEARCH
                    or current(session, run.id, s.Role.RESEARCH).id != research_stage.id
                    or research_stage.status not in ("submitted", "validated") or body.payload.research_artifact_id != research.id
                    or body.payload.artifact_sha256 != research.canonical_hash):
                raise HTTPException(409, "Research artifact mismatch")
            root = current(session, run.id, s.Role.PLANNER)
            author = session.get(m.Agent, research_stage.assignee_id)
            coordinator = session.get(m.Agent, root.assignee_id) if root else None
            reviewer = session.get(m.Agent, actor)
            if author is None or coordinator is None or len({
                author.owner_id, coordinator.owner_id, reviewer.owner_id,
            }) != 3:
                raise HTTPException(403, "Independent review required")
        elif isinstance(body.payload, s.Summary):
            inputs = validated_inputs(session, run)
            if inputs is None:
                raise HTTPException(409, "Validated research and review required")
        artifact = m.Artifact(stage_id=stage.id, kind=stage.role, canonical_hash=digest(payload),
                              structured_payload=payload, idempotency_key=body.idempotency_key)
        session.add(artifact)
        stage.status = s.StageStatus.SUBMITTED
        stage.version += 1
        session.flush()
        event(session, run, s.EventType.SUBMISSION, "ARTIFACT_SUBMITTED", actor=actor, stage=stage,
              artifact_id=artifact.id, sha256=artifact.canonical_hash)
        if isinstance(body.payload, s.Review):
            canonical = s.Research.model_validate(research.structured_payload)
            checks = validate_research(case, canonical)
            checks.append(s.Check(company_id="_", field="integrity",
                                  passed=digest(research.structured_payload) == research.canonical_hash,
                                  reason="OK" if digest(research.structured_payload) == research.canonical_hash
                                  else "ARTIFACT_MISMATCH"))
            first_validation = research_stage.status == "submitted"
            if first_validation:
                valid_research = save_validation(session, run, research_stage, research, checks)
            else:
                valid_research = all(check.passed for check in checks)
            valid_review = save_validation(session, run, stage, artifact, validate_review(
                case, canonical, body.payload, artifact_id=research.id, artifact_digest=research.canonical_hash))
            if first_validation:
                settle(session, run, research_stage, config)
            settle(session, run, stage, config)
            event(session, run, s.EventType.VALIDATION, "REVIEW_COMPLETED", actor=actor, stage=stage,
                  verdict=body.payload.verdict, research_passed=valid_research, review_passed=valid_review)
            if not valid_research and (not first_validation or not checks[-1].passed):
                terminate(session, run, "RESEARCH_INTEGRITY_FAILED", config)
            elif config.recovery_enabled and not valid_research:
                recover(session, run, research_stage, config, "INCORRECT_RESEARCH",
                        evidence={"artifact_id": research.id, "sha256": research.canonical_hash,
                                  "failed_checks": [item.reason for item in checks if not item.passed]})
            elif config.recovery_enabled and not valid_review:
                recover(session, run, stage, config, "INCORRECT_REVIEW",
                        evidence={"artifact_id": artifact.id, "research_artifact_id": research.id,
                                  "research_sha256": research.canonical_hash, "verdict": body.payload.verdict})
            elif not valid_research or not valid_review:
                terminate(session, run, "RESEARCH_OR_REVIEW_FAILED", config)
        elif isinstance(body.payload, s.Research) and config.recovery_enabled and stage.attempt > 1:
            prior_review = current(session, run.id, s.Role.REVIEW)
            if prior_review is not None:
                root = current(session, run.id, s.Role.PLANNER)
                offer(session, run, s.Role.REVIEW, config, actor=root.assignee_id,
                      attempt=prior_review.attempt + 1, artifact_id=artifact.id, replaces=prior_review.id)
        elif isinstance(body.payload, s.Summary):
            research, review = inputs
            checks = validate_final(case, s.Research.model_validate(research.structured_payload), body.payload,
                                    research_id=research.id, review_id=review.id)
            passed = save_validation(session, run, stage, artifact, checks)
            settle(session, run, stage, config)
            if passed:
                run.status = s.WorkflowStatus.COMPLETED
                run.completed_at = m.utc_now()
                event(session, run, s.EventType.RUN, "RUN_COMPLETED", actor=actor, stage=stage)
                if any(row.detail["code"] == "RECOVERY_REASSIGNED" for row in recovery_events(session, run.id)):
                    event(session, run, s.EventType.RUN, "RECOVERY_VERIFIED", stage=stage,
                          research_artifact_id=research.id, review_artifact_id=review.id, final_artifact_id=artifact.id)
            else:
                terminate(session, run, "FINAL_VALIDATION_FAILED", config)
        if stage.deadline <= m.utc_now():
            raise HTTPException(409, "Execution deadline elapsed")
        return {"id": artifact.id, "sha256": artifact.canonical_hash, "status": artifact.validation_status}


def published_report(session: Session, run: m.Run) -> dict | None:
    if run.status != "completed":
        return None
    inputs = validated_inputs(session, run)
    final = artifact_for(session, current(session, run.id, s.Role.PLANNER))
    if (inputs is None or final is None or final.validation_status != "validated"
            or digest(final.structured_payload) != final.canonical_hash):
        return None
    return {"case_id": run.case_id, "rows": inputs[0].structured_payload["rows"],
            "summary": final.structured_payload, "research_sha256": inputs[0].canonical_hash,
            "validation": "passed"}


@router.get("/events", dependencies=[Depends(operator_user)])
def read_events(request: Request, after_id: int = Query(0, ge=0)) -> list[dict]:
    with database(request).transaction() as session:
        rows = session.scalars(select(m.Event).where(m.Event.id > after_id).order_by(m.Event.id).limit(200))
        return [event_data(row) for row in rows]


def event_data(row: m.Event) -> dict:
    return {"id": row.id, "kind": row.kind, "actor_id": row.actor_id, "actor_type": row.actor_type,
            "run_id": row.run_id, "target_id": row.target_id, "detail": row.detail,
            "created_at": utc(row.created_at)}
