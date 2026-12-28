from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m, schemas as s
from .security import HumanPrincipal, database, demo_controller, operator_user, settings
from .workflow import artifact_data, find, terminate

router = APIRouter(prefix="/admin")
ACTIVE_RUNS = (s.WorkflowStatus.CREATED, s.WorkflowStatus.RUNNING)
ACTIVE_PARTICIPATION = ("pending", "offered", "accepted", "submitted", "validated")


class ControlResult(s.Contract):
    status: str
    changed: bool
    event_id: int
    cancelled_runs: list[s.Id]
    epoch: int | None = None


def audit(session: Session, target_id: str, code: str, reason: str, *,
          run_id: str | None = None, **detail: object) -> int:
    item = m.Event(kind=s.EventType.CONTROL, actor_type="operator", actor_id="operator",
                   target_id=target_id, run_id=run_id, detail={"code": code, "reason": reason, **detail})
    session.add(item)
    session.flush()
    return item.id


@router.post("/runs/{run_id}/cancel", responses={409: {"model": ControlResult}})
def cancel(run_id: s.Id, body: s.ControlRequest, request: Request, response: Response,
           principal: Annotated[HumanPrincipal, Depends(operator_user)]) -> ControlResult:
    with database(request).transaction(write=True) as session:
        run = find(session, m.Run, run_id)
        if not principal.can_control_demo and run.owner_user_id != principal.user_id:
            raise HTTPException(403, "Administrator or workflow owner permission required")
        previous = run.status
        if previous in ACTIVE_RUNS:
            terminate(session, run, "OPERATOR_CANCELLED", settings(request), cancelled=True)
            code = "OPERATOR_RUN_CANCELLED"
        elif previous == s.WorkflowStatus.CANCELLED:
            code = "RUN_ALREADY_CANCELLED"
        else:
            code = "RUN_ALREADY_TERMINAL"
            response.status_code = 409
        changed = previous != run.status
        event_id = audit(session, run.id, code, body.reason, run_id=run.id,
                         previous_status=previous, status=run.status, changed=changed)
        return ControlResult(status=run.status, changed=changed, event_id=event_id,
                             cancelled_runs=[run.id] if changed else [])


def set_agent_status(agent_id: str, status: s.AgentStatus, reason: str, request: Request) -> ControlResult:
    with database(request).transaction(write=True) as session:
        agent = session.get(m.Agent, agent_id)
        if agent is None:
            raise HTTPException(404, "Unknown agent")
        previous = agent.status
        cancelled = []
        if previous != status:
            agent.status = status
            agent.last_seen = None
            if status == s.AgentStatus.SUSPENDED:
                affected = list(session.scalars(select(m.Run).where(
                    m.Run.status.in_(ACTIVE_RUNS),
                    m.Run.id.in_(select(m.Stage.run_id).where(
                        m.Stage.assignee_id == agent.id, m.Stage.status.in_(ACTIVE_PARTICIPATION))),
                ).order_by(m.Run.id)))
                for run in affected:
                    terminate(session, run, "AGENT_SUSPENDED", settings(request), cancelled=True)
                    cancelled.append(run.id)
        event_id = audit(session, agent.id, "AGENT_SUSPENDED" if status == s.AgentStatus.SUSPENDED
                         else "AGENT_RESTORED", reason, previous_status=previous, status=status,
                         changed=previous != status, cancelled_runs=cancelled)
        return ControlResult(status=status, changed=previous != status, event_id=event_id,
                             cancelled_runs=cancelled)


@router.post("/agents/{agent_id}/suspend", dependencies=[Depends(demo_controller)])
def suspend(agent_id: s.Digest, body: s.ControlRequest, request: Request) -> ControlResult:
    return set_agent_status(agent_id, s.AgentStatus.SUSPENDED, body.reason, request)


@router.post("/agents/{agent_id}/restore", dependencies=[Depends(demo_controller)])
def restore(agent_id: s.Digest, body: s.ControlRequest, request: Request) -> ControlResult:
    return set_agent_status(agent_id, s.AgentStatus.ACTIVE, body.reason, request)


def set_network_status(status: s.NetworkStatus, reason: str, request: Request) -> ControlResult:
    with database(request).transaction(write=True) as session:
        network = session.get(m.NetworkState, 1)
        if network is None:
            raise HTTPException(503, "Missing persisted network state")
        changed = network.status != status
        previous = network.status
        cancelled = []
        if changed:
            network.status = status
            if status == s.NetworkStatus.STOPPED:
                network.epoch += 1
                active = list(session.scalars(select(m.Run).where(m.Run.status.in_(ACTIVE_RUNS))
                                              .order_by(m.Run.id)))
                for run in active:
                    terminate(session, run, "NETWORK_STOPPED", settings(request), cancelled=True)
                    cancelled.append(run.id)
        event_id = audit(session, "network", "NETWORK_STOPPED" if status == s.NetworkStatus.STOPPED
                         else "NETWORK_RESUMED", reason, previous_status=previous, status=status,
                         epoch=network.epoch, changed=changed, cancelled_runs=cancelled)
        return ControlResult(status=status, changed=changed, event_id=event_id,
                             cancelled_runs=cancelled, epoch=network.epoch)


@router.post("/network/stop", dependencies=[Depends(demo_controller)])
def stop(body: s.ControlRequest, request: Request) -> ControlResult:
    return set_network_status(s.NetworkStatus.STOPPED, body.reason, request)


@router.post("/network/resume", dependencies=[Depends(demo_controller)])
def resume(body: s.ControlRequest, request: Request) -> ControlResult:
    return set_network_status(s.NetworkStatus.RUNNING, body.reason, request)


class StoredArtifact(s.Contract):
    id: s.Id
    sha256: s.Digest
    status: s.ValidationStatus
    payload: dict
    stage_id: s.Id
    role: s.Role


@router.get("/runs/{run_id}/artifacts", dependencies=[Depends(operator_user)])
def inspect_artifacts(run_id: s.Id, request: Request) -> list[StoredArtifact]:
    with database(request).transaction() as session:
        find(session, m.Run, run_id)
        rows = session.execute(select(m.Artifact, m.Stage).join(
            m.Stage, m.Stage.id == m.Artifact.stage_id).where(m.Stage.run_id == run_id)
            .order_by(m.Artifact.created_at, m.Artifact.id))
        return [StoredArtifact(**artifact_data(artifact), stage_id=stage.id, role=stage.role)
                for artifact, stage in rows]
