from datetime import timedelta
from pathlib import Path

from server.app import models as m
from server.app.config import Settings
from server.app.db import Database
from server.app.discovery import rank_candidates
from server.app.schemas import Role
from server.app.workflow import offer, reap, stages


def test_candidate_filters_and_tie_breaking(tmp_path: Path) -> None:
    database = Database(Settings(runtime_dir=tmp_path))
    database.initialize()
    try:
        with database.transaction() as session:
            session.add_all(m.Owner(id=owner, display_name=owner) for owner in ("a", "b", "c"))
            session.flush()
            now = m.utc_now()
            agents = {}
            for code, options in {
                "a": {"owner_id": "a"}, "b": {"trust_score": 70}, "c": {"trust_score": 70},
                "d": {"trust_score": 29}, "e": {"last_seen": now - timedelta(seconds=6)},
                "f": {"status": "suspended"}, "1": {"permissions": ["accept"]},
                "2": {"capabilities": ["plan"]}, "3": {"owner_id": "c"}, "4": {},
            }.items():
                fields = {"id": code * 64, "name": code, "owner_id": "b", "public_key": code.encode() * 32,
                          "capabilities": ["research", "fact_check"], "permissions": ["accept", "read_assigned", "submit"],
                          "last_seen": now}
                agent = m.Agent(**(fields | options))
                agents[code] = agent
                session.add(agent)
            session.flush()
            result = rank_candidates(session, "run", Role.RESEARCH, 30, agents["a"])
            assert [x.agent_id[0] for x in result if x.eligible] == ["b", "c", "3", "4"]
            reasons = {x.agent_id[0]: x.reasons for x in result}
            assert reasons["a"] == ["SAME_OWNER"]
            assert reasons["d"] == ["TRUST_BELOW_THRESHOLD"]
            assert reasons["e"] == ["AGENT_OFFLINE"]
            assert reasons["f"] == ["AGENT_SUSPENDED"]
            assert reasons["1"] == ["INSUFFICIENT_PERMISSION"]
            assert reasons["2"] == ["CAPABILITY_MISMATCH"]
            review = rank_candidates(session, "run", Role.REVIEW, 30, agents["a"], agents["3"])
            assert not next(x for x in review if x.agent_id == agents["3"].id).eligible
    finally:
        database.engine.dispose()


def test_expired_offer_reassigns_then_fails_without_penalty(tmp_path: Path) -> None:
    config = Settings(runtime_dir=tmp_path)
    database = Database(config)
    database.initialize()
    try:
        with database.transaction(write=True) as session:
            session.add(m.Owner(id="owner", display_name="Owner"))
            session.flush()
            for code in ("a", "b"):
                session.add(m.Agent(id=code * 64, name=code, owner_id="owner",
                                    public_key=code.encode() * 32, last_seen=m.utc_now(),
                                    capabilities=["plan"],
                                    permissions=["discover", "delegate", "accept", "read_assigned", "submit"]))
            run = m.Run(id="run", operator_id="operator", case_id="case-a", dataset_version="v1",
                        case_fingerprint="0"*64, status="running", epoch=0)
            session.add(run)
            session.flush()
            first = offer(session, run, Role.PLANNER, config, actor="operator")
            assert first.assignee_id == "a"*64
            first.offer_deadline = m.utc_now()
        reap(database, config)
        with database.transaction(write=True) as session:
            first, second = stages(session, "run")
            assert first.status == "expired" and second.assignee_id == "b"*64 and second.attempt == 2
            second.offer_deadline = m.utc_now()
        reap(database, config)
        with database.transaction() as session:
            assert session.get(m.Run, "run").status == "failed"
            assert all(session.get(m.Agent, code * 64).trust_score == 50 for code in ("a", "b"))
    finally:
        database.engine.dispose()
