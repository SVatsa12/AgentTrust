import asyncio
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from server.app import models as m
from server.app.config import Settings
from server.app.db import Database
from server.app.main import create_app
from server.app.request_limits import MAX_BODY_BYTES
from server.app.schemas import Registration


def test_startup(tmp_path: Path) -> None:
    app = create_app(Settings(runtime_dir=tmp_path))

    async def probe() -> None:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
                response = await client.get("/health")
                assert response.status_code == 200
                assert response.json() == {"status": "ok", "database": "available"}
                assert (await client.get("/docs")).status_code == 200
                assert "/health" in (await client.get("/openapi.json")).json()["paths"]
                with app.state.database.transaction() as session:
                    session.execute(text("DELETE FROM network_state"))
                assert (await client.get("/health")).status_code == 503

    asyncio.run(probe())


def test_request_body_limit_bounds_declared_and_streamed_bodies(tmp_path: Path) -> None:
    app = create_app(Settings(runtime_dir=tmp_path))

    async def probe() -> None:
        async def chunks():
            yield b" " * MAX_BODY_BYTES
            yield b" "

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
                for request in ({"content": b" " * (MAX_BODY_BYTES + 1)}, {"content": chunks()}):
                    result = await client.post("/runs", **request)
                    assert result.status_code == 413
                    assert result.json()["code"] == "BODY_TOO_LARGE"
                result = await client.post("/runs", content=b"{" + b" " * (MAX_BODY_BYTES - 1),
                                           headers={"content-type": "application/json"})
                assert result.status_code == 422
                assert (await client.get("/health")).status_code == 200

    asyncio.run(probe())


def test_file_database_read_transaction_keeps_snapshot(db: Database) -> None:
    with db.transaction() as reader:
        original = reader.scalar(text("SELECT epoch FROM network_state"))
        with db.transaction(write=True) as writer:
            writer.execute(text("UPDATE network_state SET epoch=epoch+1"))
        assert reader.scalar(text("SELECT epoch FROM network_state")) == original
    with db.transaction() as reader:
        assert reader.scalar(text("SELECT epoch FROM network_state")) == original + 1


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(Settings(runtime_dir=tmp_path))
    database.initialize()
    try:
        yield database
    finally:
        database.engine.dispose()


def test_initialize(db: Database) -> None:
    assert len(inspect(db.engine).get_table_names()) == 17
    with db.transaction() as session:
        for name, value in [("foreign_keys", 1), ("journal_mode", "wal"), ("busy_timeout", 5000)]:
            assert session.scalar(text(f"PRAGMA {name}")) == value
        network = session.get(m.NetworkState, 1)
        assert network.status == "running"
        network.status = "stopped"
    db.initialize()
    with db.transaction() as session:
        assert session.get(m.NetworkState, 1).status == "stopped"


def agent(**changes: object) -> m.Agent:
    fields = dict(id="a"*64, name="A", public_key=b"a"*32, owner_id="owner",
                  capabilities=["research"], permissions=["submit"])
    return m.Agent(**(fields | changes))


@pytest.mark.parametrize("changes", [
    {"owner_id": "missing"}, {"trust_score": -1}, {"trust_score": 101},
    {"status": "invalid"}, {"id": "a"*64}, {"name": "A"}, {"public_key": b"a"*32},
])
def test_agent_constraints(db: Database, changes: dict) -> None:
    with db.transaction() as session:
        session.add(m.Owner(id="owner", display_name="Owner"))
        session.flush()
        session.add(agent())
    with pytest.raises(IntegrityError), db.transaction() as session:
        session.add(agent(**(dict(id="b"*64, name="B", public_key=b"b"*32) | changes)))
    with db.transaction() as session:
        assert session.get(m.Agent, "a"*64).trust_score == 50
        assert session.get(m.Agent, "b"*64) is None


def test_settlement_and_rewards(db: Database) -> None:
    with db.transaction() as session:
        session.add(m.Owner(id="owner", display_name="Owner"))
        session.add(m.Run(id="run", case_id="case-a", dataset_version="v1", operator_id="op",
                          case_fingerprint="f"*64, status="running", epoch=0))
        session.flush()
        session.add_all([agent(), agent(id="b"*64, name="B", public_key=b"b"*32)])
        for i in (1, 2):
            session.add(m.Stage(id=str(i), run_id="run", role="research", attempt=i, status="validated"))
    reward = dict(worker_owner_id="owner", role="research", case_fingerprint="f"*64)
    rating = dict(stage_id="1", rater_id="a"*64, ratee_id="b"*64, score=5, note="")
    with db.transaction() as session:
        session.add(m.Settlement(stage_id="1", outcome="valid"))
        session.add(m.RewardEligibility(stage_id="1", **reward))
        session.add(m.Rating(**rating))
    for duplicate in (m.Settlement(stage_id="1", outcome="invalid"),
                      m.RewardEligibility(stage_id="2", **reward), m.Rating(**rating)):
        with pytest.raises(IntegrityError), db.transaction() as session:
            session.add(duplicate)


def test_registration_blocks_policy_claims() -> None:
    fields = dict(ticket_id="enroll", ticket="private", name="Agent",
                  public_key="a"*64, signature="b"*128)
    assert "ticket" not in Registration(**fields).model_dump()
    with pytest.raises(ValidationError):
        Registration(**fields, permissions=["rate"])
