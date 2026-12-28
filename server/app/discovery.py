from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m, schemas as s

CAPABILITY = {s.Role.PLANNER: "plan", s.Role.RESEARCH: "research", s.Role.REVIEW: "fact_check"}
WORK_PERMISSIONS = {"accept", "read_assigned", "submit"}
BUSY = ("offered", "accepted", "submitted")


def rank_candidates(session: Session, run_id: str, role: s.Role, threshold: int,
                    requester: m.Agent | None = None, researcher: m.Agent | None = None, *,
                    exclude_failed_owners: bool = False) -> list[s.Candidate]:
    agents = session.scalars(select(m.Agent).order_by(m.Agent.trust_score.desc(), m.Agent.id))
    busy = set(session.scalars(select(m.Stage.assignee_id).where(m.Stage.status.in_(BUSY))))
    excluded = set(session.scalars(select(m.Stage.assignee_id).where(
        m.Stage.run_id == run_id, m.Stage.status.in_(("expired", "timed_out", "rejected")))))
    owners = {a.owner_id for a in (requester, researcher) if a is not None}
    failed_owners = set()
    if exclude_failed_owners:
        failed_owners = set(session.scalars(select(m.Agent.owner_id).join(m.Stage, m.Stage.assignee_id == m.Agent.id)
                                           .where(m.Stage.run_id == run_id, m.Stage.role == role,
                                                  m.Stage.status.in_(("expired", "timed_out", "rejected")))))
    now = m.utc_now()
    required = WORK_PERMISSIONS | ({"discover", "delegate"} if role == s.Role.PLANNER else set())
    result = []
    for agent in agents:
        reasons = [
            code for excluded_by, code in (
                (agent.status != "active", "AGENT_SUSPENDED"),
                (agent.last_seen is None or agent.last_seen < now - timedelta(seconds=5), "AGENT_OFFLINE"),
                (CAPABILITY[role] not in agent.capabilities, "CAPABILITY_MISMATCH"),
                (not required.issubset(agent.permissions), "INSUFFICIENT_PERMISSION"),
                (agent.trust_score < threshold, "TRUST_BELOW_THRESHOLD"),
                (agent.owner_id in owners, "SAME_OWNER"),
                (agent.id in busy, "AGENT_BUSY"),
                (agent.id in excluded, "PREVIOUS_FAILURE"),
                (agent.owner_id in failed_owners, "PREVIOUS_FAILED_OWNER"),
            ) if excluded_by
        ]
        result.append(s.Candidate(agent_id=agent.id, trust_score=agent.trust_score,
                                  eligible=not reasons, reasons=reasons))
    return result
