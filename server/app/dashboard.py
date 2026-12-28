from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import case, func, select

from . import models as m, schemas as s
from .identity import POLICIES, Profile, profile, utc
from .security import database, operator_user
from .web import PROJECT_ROOT

router = APIRouter(prefix="/admin/dashboard", dependencies=[Depends(operator_user)])


@router.get("/defense-evidence", response_class=FileResponse)
def defense_evidence() -> FileResponse:
    path = PROJECT_ROOT / "docs" / "defense_evidence.json"
    if not path.is_file():
        raise HTTPException(404, "No recorded defense evidence")
    return FileResponse(path, media_type="application/json", headers={"Cache-Control": "no-store"})


class DashboardAgent(Profile):
    role: s.Role | None
    online: bool
    available: bool
    validated_work: int
    rejected_work: int
    reward_eligible_work: int
    duplicate_rewards_prevented: int


class DashboardStage(s.StageView):
    offer_deadline: datetime | None
    requester_id: s.Digest | None


class DashboardRun(s.RunView):
    owner_user_id: str | None = None
    created_at: datetime
    completed_at: datetime | None
    stages: list[DashboardStage]


class DashboardCase(s.RunCreate):
    objective: Literal["verified_capacity_factor"] = "verified_capacity_factor"


class DashboardSnapshot(s.Contract):
    network: s.ControlView
    agents: list[DashboardAgent]
    workflow_counts: dict[s.WorkflowStatus, int]
    runs: list[DashboardRun]
    cases: list[DashboardCase]
    stop_cancelled_runs: list[s.Id]
    stop_event_id: int | None
    minimum_discovery_trust: int


class ReputationReceipt(s.Contract):
    id: str
    agent_id: s.Digest
    run_id: str | None
    stage_id: str | None
    reason: str
    old_score: int | None
    new_score: int | None
    applied_delta: int
    evidence: dict
    created_at: datetime


@router.get("/reputation")
def reputation_receipts(request: Request, run_id: s.Id | None = None,
                        agent_id: s.Digest | None = None) -> list[ReputationReceipt]:
    if (run_id is None) == (agent_id is None):
        raise HTTPException(422, "Specify a workflow or an agent")
    history_filter = m.TrustEvent.run_id == run_id if run_id else m.TrustEvent.agent_id == agent_id
    audit_filter = m.Event.run_id == run_id if run_id else m.Event.actor_id == agent_id
    with database(request).transaction() as session:
        receipts = [ReputationReceipt(
            id=row.id, agent_id=row.agent_id, run_id=row.run_id, stage_id=row.stage_id,
            reason=row.reason, old_score=row.old_score, new_score=row.new_score,
            applied_delta=row.applied_delta, evidence=row.evidence, created_at=utc(row.created_at),
        ) for row in session.scalars(select(m.TrustEvent).where(history_filter))]
        duplicates = session.scalars(select(m.Event).where(
            audit_filter, m.Event.kind == s.EventType.TRUST,
            m.Event.detail["code"].as_string() == "REWARD_ALREADY_EARNED",
            m.Event.actor_id.is_not(None),
        ))
        for row in duplicates:
            score = row.detail.get("old_score")
            if score is None:
                # Legacy receipts have no score. Use the latest preceding scored audit entry for this agent.
                score = session.scalar(select(m.Event.detail["new_score"].as_integer()).where(
                    m.Event.actor_id == row.actor_id, m.Event.kind == s.EventType.TRUST,
                    m.Event.id < row.id, func.json_type(m.Event.detail, "$.new_score") == "integer",
                ).order_by(m.Event.id.desc()).limit(1))
            evidence = row.detail.get("evidence")
            if evidence is None:
                validation = session.execute(select(m.Artifact, m.Validation).join(
                    m.Validation, m.Validation.artifact_id == m.Artifact.id,
                ).where(m.Artifact.stage_id == row.target_id)).one_or_none()
                if validation:
                    artifact, check = validation
                    evidence = {"artifact_id": artifact.id, "validation_id": check.id,
                                "sha256": artifact.canonical_hash, "outcome": "valid" if check.passed else "invalid",
                                "failed_checks": [item for item in check.checks if not item["passed"]]}
            receipts.append(ReputationReceipt(
                id=f"audit-{row.id}", agent_id=row.actor_id, run_id=row.run_id, stage_id=row.target_id,
                reason="REWARD_ALREADY_EARNED", old_score=score, new_score=score, applied_delta=0,
                evidence=evidence or {}, created_at=utc(row.created_at),
            ))
        return sorted(receipts, key=lambda item: (item.created_at, item.id), reverse=True)


@router.get("", response_model=DashboardSnapshot)
def dashboard_snapshot(request: Request) -> DashboardSnapshot:
    with database(request).transaction() as session:
        network = session.get(m.NetworkState, 1)
        if network is None:
            raise HTTPException(503, "Network unavailable")
        counts = dict(session.execute(select(m.Run.status, func.count()).group_by(m.Run.status)).all())
        active = ("created", "running")
        runs = list(session.scalars(select(m.Run).order_by(
            case((m.Run.status.in_(active), 0), else_=1), m.Run.created_at.desc(), m.Run.id
        ).limit(60)))
        stages: dict[str, list[DashboardStage]] = {run.id: [] for run in runs}
        for stage in session.scalars(select(m.Stage).where(m.Stage.run_id.in_(stages))
                                     .order_by(m.Stage.created_at, m.Stage.id)):
            stages[stage.run_id].append(DashboardStage(
                id=stage.id, run_id=stage.run_id, role=stage.role, status=stage.status,
                version=stage.version, attempt=stage.attempt, assignee_id=stage.assignee_id, requester_id=stage.requester_id,
                deadline=utc(stage.deadline) if stage.deadline else None,
                offer_deadline=utc(stage.offer_deadline) if stage.offer_deadline else None,
            ))
        busy = set(session.scalars(select(m.Stage.assignee_id).where(
            m.Stage.status.in_(("offered", "accepted", "submitted")))))
        outcomes = {(agent, status): count for agent, status, count in session.execute(
            select(m.Stage.assignee_id, m.Stage.status, func.count())
            .where(m.Stage.status.in_(("validated", "rejected")))
            .group_by(m.Stage.assignee_id, m.Stage.status)
        )}
        reward_eligible = dict(session.execute(
            select(m.Stage.assignee_id, func.count()).join(m.RewardEligibility, m.RewardEligibility.stage_id == m.Stage.id)
            .group_by(m.Stage.assignee_id)
        ).all())
        duplicate_rewards = dict(session.execute(
            select(m.Event.actor_id, func.count()).where(
                m.Event.kind == s.EventType.TRUST,
                m.Event.detail["code"].as_string() == "REWARD_ALREADY_EARNED",
            ).group_by(m.Event.actor_id)
        ).all())
        cutoff = m.utc_now() - timedelta(seconds=5)
        agents = []
        for agent in session.scalars(select(m.Agent).order_by(m.Agent.name)):
            online = agent.last_seen is not None and agent.last_seen >= cutoff
            role = next((role for role, (capabilities, permissions) in POLICIES.items()
                         if set(capabilities) == set(agent.capabilities) and set(permissions) == set(agent.permissions)), None)
            agents.append(DashboardAgent(
                **profile(session, agent).model_dump(), role=role, online=online,
                available=(online and agent.status == "active" and network.status == "running"
                           and agent.id not in busy),
                validated_work=outcomes.get((agent.id, "validated"), 0),
                rejected_work=outcomes.get((agent.id, "rejected"), 0),
                reward_eligible_work=reward_eligible.get(agent.id, 0),
                duplicate_rewards_prevented=duplicate_rewards.get(agent.id, 0),
            ))
        version, cases = request.app.state.dataset
        stop = session.scalar(select(m.Event).where(
            m.Event.kind == s.EventType.CONTROL, m.Event.detail["code"].as_string() == "NETWORK_STOPPED",
            m.Event.detail["epoch"].as_integer() == network.epoch,
            m.Event.detail["changed"].as_boolean().is_(True),
        ).order_by(m.Event.id.desc()).limit(1)) if network.status == "stopped" else None
        return DashboardSnapshot(
            network=s.ControlView(status=network.status, epoch=network.epoch), agents=agents,
            workflow_counts=counts,
            runs=[DashboardRun(id=run.id, case_id=run.case_id, dataset_version=run.dataset_version,
                               status=run.status, epoch=run.epoch, owner_user_id=run.owner_user_id,
                               created_at=utc(run.created_at),
                               completed_at=utc(run.completed_at) if run.completed_at else None,
                               stages=stages[run.id]) for run in runs],
            cases=[DashboardCase(case_id=case_id, dataset_version=version) for case_id in cases],
            stop_cancelled_runs=stop.detail["cancelled_runs"] if stop else [],
            stop_event_id=stop.id if stop else None,
            minimum_discovery_trust=request.app.state.settings.min_discovery_trust,
        )
