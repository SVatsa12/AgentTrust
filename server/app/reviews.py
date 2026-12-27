from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from . import models as m, schemas as s
from .identity import AgentId, Reader, utc
from .security import authorized, database
from .trust import record

router = APIRouter()
TERMINAL_WORK = ("validated", "rejected", "timed_out")


class Feedback(s.RatingRequest):
    stage_id: s.Id
    rater_id: s.Digest
    created_at: datetime


def feedback(row: m.Rating) -> Feedback:
    return Feedback(stage_id=row.stage_id, rater_id=row.rater_id, ratee_id=row.ratee_id,
                    score=row.score, note=row.note, created_at=utc(row.created_at))


@router.post("/stages/{stage_id}/ratings", status_code=201)
def rate(stage_id: s.Id, body: s.RatingRequest, request: Request, actor: AgentId) -> Feedback:
    failure: tuple[int, str] | None = None
    result = None
    with database(request).transaction(write=True) as session:
        stage = session.get(m.Stage, stage_id)
        if stage is None:
            raise HTTPException(404, "Stage not found")
        try:
            rater = authorized(session, actor, permission=s.Permission.RATE)
        except HTTPException as exc:
            failure = (exc.status_code, "RATER_NOT_AUTHORIZED")
        else:
            recipient = session.get(m.Agent, body.ratee_id)
            participated = session.scalar(select(m.Stage.id).where(
                m.Stage.run_id == stage.run_id, m.Stage.assignee_id == actor,
                m.Stage.id != stage.id, m.Stage.status.in_(TERMINAL_WORK),
            ).limit(1))
            if actor == body.ratee_id:
                failure = (403, "SELF_RATING")
            elif recipient is None or stage.assignee_id != body.ratee_id:
                failure = (403, "RECIPIENT_NOT_ASSIGNEE")
            elif recipient.owner_id == rater.owner_id:
                failure = (403, "SAME_OWNER")
            elif stage.status not in TERMINAL_WORK:
                failure = (409, "STAGE_NOT_TERMINAL")
            elif participated is None:
                failure = (403, "NONPARTICIPANT")
            else:
                row = session.scalars(insert(m.Rating).values(
                    stage_id=stage.id, rater_id=actor, **body.model_dump(),
                ).on_conflict_do_nothing().returning(m.Rating)).one_or_none()
                if row is None:
                    failure = (409, "DUPLICATE_RATING")
                else:
                    result = feedback(row)
        if failure:
            record(session, stage, s.EventType.RATING, "RATING_REJECTED", actor, reason=failure[1])
        else:
            record(session, stage, s.EventType.RATING, "RATING_ACCEPTED", actor,
                   ratee_id=body.ratee_id, reputation_delta=0)
    if failure:
        raise HTTPException(*failure)
    assert result is not None
    return result


@router.get("/agents/{agent_id}/ratings")
def ratings(agent_id: s.Digest, request: Request, actor: Reader) -> list[Feedback]:
    with database(request).transaction() as session:
        if actor != "operator":
            authorized(session, actor)
        if session.get(m.Agent, agent_id) is None:
            raise HTTPException(404, "Unknown agent")
        rows = session.scalars(select(m.Rating).where(m.Rating.ratee_id == agent_id)
                               .order_by(m.Rating.created_at, m.Rating.id))
        return [feedback(row) for row in rows]
