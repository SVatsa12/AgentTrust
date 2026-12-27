from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

from server.app import models as m
from server.app.config import Settings
from server.app.db import Database
from server.app.trust import settle
from server.app.workflow import reap


def test_owner_gate_clamping_and_concurrent_settlement(tmp_path: Path) -> None:
    config = Settings(runtime_dir=tmp_path, reward=7, invalid_penalty=-12)
    db = Database(config)
    db.initialize()
    try:
        with db.transaction(write=True) as session:
            session.add(m.Owner(id="owner", display_name="Owner"))
            session.flush()
            for code, score in [("a", 98), ("b", 50), ("c", 3)]:
                session.add(m.Agent(id=code*64, name=code, owner_id="owner", public_key=code.encode()*32,
                                    capabilities=["research"], permissions=["submit"], trust_score=score))
            session.flush()
            work = [("first", "a", "case-a", True), ("second", "b", "case-a", True),
                    ("third", "b", "case-b", True), ("fourth", "c", "case-b", False)]
            for stage_id, code, case, valid in work:
                run = m.Run(id=stage_id, operator_id="operator", case_id=case, case_fingerprint=case,
                            dataset_version="v1", status="running", epoch=0)
                session.add(run)
                session.flush()
                stage = m.Stage(id=stage_id, run_id=run.id, role="research", assignee_id=code*64,
                                status="validated" if valid else "rejected")
                session.add(stage)
                session.flush()
                session.add(m.Artifact(id=stage_id, stage_id=stage.id, kind="research", canonical_hash="0"*64,
                                       idempotency_key="one", structured_payload={},
                                       validation_status="validated" if valid else "rejected"))
                session.flush()
                session.add(m.Validation(artifact_id=stage_id, passed=valid, checks=[]))

        def apply(stage_id: str) -> None:
            with db.transaction(write=True) as session:
                settle(session, session.get(m.Run, stage_id), session.get(m.Stage, stage_id), config)

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(apply, ("first", "first")))
        for label in ("second", "third", "fourth"):
            apply(label)
        with db.transaction() as session:
            assert [session.get(m.Agent, code*64).trust_score for code in "abc"] == [100, 57, 0]
            assert session.get(m.Settlement, "second").trust_event_id is None
            events = {event.stage_id: event for event in session.scalars(select(m.TrustEvent))}
            assert set(events) == {"first", "third", "fourth"}
            assert (events["first"].requested_delta, events["first"].applied_delta) == (7, 2)
            assert (events["fourth"].requested_delta, events["fourth"].applied_delta) == (-12, -3)
    finally:
        db.engine.dispose()


def test_reaper_charges_only_accepted_timeout(tmp_path: Path) -> None:
    config = Settings(runtime_dir=tmp_path)
    db = Database(config)
    db.initialize()
    try:
        with db.transaction(write=True) as session:
            session.add(m.Owner(id="owner", display_name="Owner"))
            session.flush()
            for code in ("a", "b"):
                session.add(m.Agent(id=code*64, name=code, owner_id="owner", public_key=code.encode()*32,
                                    capabilities=["research"], permissions=["submit"]))
            session.add(m.Run(id="run", operator_id="operator", case_id="case-a", case_fingerprint="f"*64,
                              dataset_version="v1", status="running", epoch=0))
            session.flush()
            session.add(m.Stage(id="late", run_id="run", role="research", assignee_id="a"*64,
                                status="accepted", deadline=m.utc_now() - timedelta(seconds=1)))
            session.add(m.Stage(id="waiting", run_id="run", role="planner", assignee_id="b"*64,
                                status="accepted", deadline=m.utc_now() + timedelta(seconds=30)))
        reap(db, config)
        reap(db, config)
        with db.transaction() as session:
            assert session.get(m.Run, "run").status == "failed"
            assert session.get(m.Settlement, "late").outcome == "timeout"
            assert session.get(m.Settlement, "waiting").outcome == "cancelled"
            assert session.get(m.Agent, "a"*64).trust_score == 47
            assert session.get(m.Agent, "b"*64).trust_score == 50
            history = session.scalars(select(m.TrustEvent)).one()
            assert history.applied_delta == -3 and history.stage_id == "late"
    finally:
        db.engine.dispose()
