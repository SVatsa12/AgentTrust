from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from . import models as m, schemas as s
from .config import Settings

OUTCOMES = {
    "validated": s.Outcome.VALID, "rejected": s.Outcome.INVALID,
    "timed_out": s.Outcome.TIMEOUT, "cancelled": s.Outcome.CANCELLED,
    "expired": s.Outcome.EXPIRED,
}
ROLE_LABELS = {s.Role.RESEARCH: "RESEARCH", s.Role.REVIEW: "REVIEW", s.Role.PLANNER: "FINAL"}


def record(session: Session, stage: m.Stage, kind: s.EventType, code: str,
           actor_id: str | None = None, **detail: object) -> None:
    session.add(m.Event(kind=kind, actor_type="agent" if actor_id else "server",
                        actor_id=actor_id, run_id=stage.run_id, target_id=stage.id,
                        detail={"code": code, **detail}))


def settle(session: Session, run: m.Run, stage: m.Stage, config: Settings) -> None:
    """Settle a server-derived terminal outcome inside the caller's write transaction."""
    outcome = OUTCOMES.get(stage.status)
    if outcome is None or stage.run_id != run.id:
        raise ValueError("Settlement requires a terminal stage in this workflow")
    session.flush()
    won = session.execute(insert(m.Settlement).values(stage_id=stage.id, outcome=outcome)
                          .on_conflict_do_nothing().returning(m.Settlement.stage_id)).scalar_one_or_none()
    if won is None:
        record(session, stage, s.EventType.SETTLEMENT, "DUPLICATE_SETTLEMENT_PREVENTED")
        return
    if outcome in (s.Outcome.CANCELLED, s.Outcome.EXPIRED):
        return

    agent = session.get(m.Agent, stage.assignee_id) if stage.assignee_id else None
    if agent is None:
        raise ValueError("Missing responsible assignee")
    evidence: dict = {"outcome": outcome, "role": stage.role}
    if outcome in (s.Outcome.VALID, s.Outcome.INVALID):
        pair = session.execute(select(m.Artifact, m.Validation).join(
            m.Validation, m.Validation.artifact_id == m.Artifact.id
        ).where(m.Artifact.stage_id == stage.id)).one()
        artifact, validation = pair
        if validation.passed != (outcome == s.Outcome.VALID) or artifact.kind != stage.role:
            raise ValueError("Validation is inconsistent with terminal stage")
        evidence.update(artifact_id=artifact.id, validation_id=validation.id, sha256=artifact.canonical_hash,
                        failed_checks=[item for item in validation.checks if not item["passed"]])
        delta = config.reward if validation.passed else config.invalid_penalty
        reason = f"{'VALID' if validation.passed else 'INVALID'}_{ROLE_LABELS[stage.role]}"
    else:
        evidence.update(deadline=stage.deadline.isoformat() + "Z" if stage.deadline else None)
        delta, reason = config.timeout_penalty, "ACCEPTED_STAGE_TIMEOUT"
    if delta > 0:
        # Root creation is operator-only. A live, same-epoch workflow and a current
        # server-created role stage are required before writing the reward gate.
        network = session.get(m.NetworkState, 1)
        latest = session.scalar(select(m.Stage.id).where(m.Stage.run_id == run.id, m.Stage.role == stage.role)
                                .order_by(m.Stage.attempt.desc()).limit(1))
        if (run.operator_id != "operator" or run.status != "running" or latest != stage.id
                or network is None or network.status != "running" or network.epoch != run.epoch):
            raise ValueError("Workflow is not reward eligible")
        gate = session.execute(insert(m.RewardEligibility).values(
            worker_owner_id=agent.owner_id, role=stage.role,
            case_fingerprint=run.case_fingerprint, stage_id=stage.id,
        ).on_conflict_do_nothing().returning(m.RewardEligibility.id)).scalar_one_or_none()
        if gate is None:
            record(session, stage, s.EventType.TRUST, "REWARD_ALREADY_EARNED", agent.id, reason=reason,
                   old_score=agent.trust_score, new_score=agent.trust_score, applied_delta=0, evidence=evidence)
            return
    if delta == 0:
        return
    previous = agent.trust_score
    agent.trust_score = min(100, max(0, previous + delta))
    applied = agent.trust_score - previous
    history = m.TrustEvent(agent_id=agent.id, old_score=previous, requested_delta=delta, applied_delta=applied,
                           new_score=agent.trust_score, evidence=evidence, run_id=run.id, stage_id=stage.id,
                           reason=reason)
    session.add(history)
    session.flush()
    session.get(m.Settlement, stage.id).trust_event_id = history.id
    code = "TRUST_INCREASED" if applied > 0 else "TRUST_DECREASED" if applied < 0 else "TRUST_CLAMPED"
    record(session, stage, s.EventType.TRUST, code, agent.id, trust_event_id=history.id,
           old_score=previous, new_score=agent.trust_score, applied_delta=applied)
