import asyncio
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from server.app import models as m
from server.app.config import Settings
from server.app.identity import POLICIES
from server.app.main import create_app
from server.app.schemas import Role
from server.app.security import issue_token
from server.app.workflow import reap
from test_controls import accept, fixture, prepare_final, read, start


@pytest.mark.parametrize("outcome", [
    "heartbeat", "timeout", "malformed", "infrastructure", "stop", "cancel", "suspend", "budget", "deadline",
])
def test_recovery_fencing_and_failure_policy(tmp_path: Path, outcome: str) -> None:
    settings = Settings(runtime_dir=tmp_path, recovery_enabled=True, recovery_heartbeat_seconds=4,
                        recovery_total_limit=1 if outcome == "budget" else 3,
                        recovery_seconds=1 if outcome == "deadline" else 180)
    app = create_app(settings)
    operator = {"Authorization": "Bearer " + settings.operator_token.get_secret_value()}
    headers = {}
    names = ((Role.PLANNER, "planner"), (Role.RESEARCH, "first"), (Role.RESEARCH, "same-owner"),
             (Role.RESEARCH, "alternate"), (Role.REVIEW, "reviewer"))

    async def exercise():
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            ids = {}
            database = app.state.database
            with database.transaction() as session:
                for index, (role, name) in enumerate(names):
                    identity = f"{index:064x}"
                    owner = "first-owner" if name == "same-owner" else name + "-owner"
                    if name != "same-owner":
                        session.add(m.Owner(id=owner, display_name=owner))
                        session.flush()
                    capabilities, permissions = POLICIES[role]
                    session.add(m.Agent(id=identity, name=name, owner_id=owner, public_key=bytes([index])*32,
                                        capabilities=capabilities, permissions=permissions, last_seen=m.utc_now()))
                    ids[name] = identity
                    headers[name] = {"Authorization": "Bearer " + issue_token(settings, identity)[0]}
            run_id = await start(client, operator)
            path = f"/runs/{run_id}"
            await accept(client, headers["planner"], (await read(client, operator, run_id))["stages"][0])
            offered = (await client.post(path + "/delegate", headers=headers["planner"],
                                         json={"role": "research"})).raise_for_status().json()
            assert offered["assignee_id"] == ids["first"]
            old = await accept(client, headers["first"], offered)
            stage_path = f"/stages/{old['id']}"
            body = {"version": old["version"], "reason": "MALFORMED_OUTPUT"}
            assert (await client.post(stage_path + "/failure", headers=headers["alternate"], json=body)).status_code == 403
            if outcome in {"heartbeat", "timeout"}:
                with database.transaction(write=True) as session:
                    if outcome == "heartbeat":
                        session.get(m.Agent, ids["first"]).last_seen = m.utc_now() - timedelta(seconds=6)
                    else:
                        session.get(m.Stage, old["id"]).deadline = m.utc_now() - timedelta(seconds=1)
                await asyncio.gather(asyncio.to_thread(reap, database, settings), asyncio.to_thread(reap, database, settings))
            elif outcome == "infrastructure":
                (await client.post(stage_path + "/progress", headers=headers["first"],
                                   json={"step":"extraction", "phase":"started", "mode":"llm",
                                         "model":"qwen3:4b"})).raise_for_status()
                result = await client.post(stage_path + "/failure", headers=headers["first"],
                                           json=body | {"reason":"MODEL_INFRASTRUCTURE_FAILURE", "model":"qwen3:4b",
                                                        "attempts":[{"outcome":"unavailable", "elapsed_ms":7}]})
                assert result.raise_for_status().json()["status"] == "failed"
            elif outcome == "suspend":
                control = f"/admin/agents/{ids['first']}"
                (await client.post(control + "/suspend", headers=operator, json={"reason":"operator suspend"})).raise_for_status()
                (await client.post(control + "/restore", headers=operator, json={"reason":"operator restore"})).raise_for_status()
            else:
                responses = await asyncio.gather(*(client.post(stage_path + "/failure", headers=headers["first"], json=body)
                                                   for _ in range(2)))
                assert sorted(item.status_code for item in responses) == [200, 409]
            result = await read(client, operator, run_id)
            if outcome in {"infrastructure", "suspend"}:
                assert result["status"] == ("failed" if outcome == "infrastructure" else "cancelled")
                assert len(result["stages"]) == 2 and not result["recovery"]
                if outcome == "suspend":
                    control = await client.get("/agents/me/control", headers=headers["first"],
                                               params={"stage_id": old["id"], "version": old["version"]})
                    assert control.raise_for_status().json()["stage_current"] is False
                return
            replacements = [row for row in result["stages"] if row["role"] == "research" and row["attempt"] == 2]
            assert len(replacements) == 1 and replacements[0]["assignee_id"] == ids["alternate"]
            assert result["recovery"][0]["detail"]["reason"] == {
                "heartbeat":"HEARTBEAT_EXPIRED", "timeout":"ASSIGNMENT_TIMEOUT",
            }.get(outcome, "MALFORMED_OUTPUT")
            assert result["status"] == "running"
            decision = (await client.get(path + "/decisions", headers=operator)).raise_for_status().json()[-1]
            same_owner = next(item for item in decision["candidates"] if item["agent_id"] == ids["same-owner"])
            assert {"PREVIOUS_FAILED_OWNER"} <= set(same_owner["reasons"])
            planner = next(item for item in decision["candidates"] if item["agent_id"] == ids["planner"])
            assert "CAPABILITY_MISMATCH" in planner["reasons"]
            assert (await client.post(stage_path + "/accept", headers=headers["first"],
                                      json={"version": old["version"]})).status_code == 409
            scores = (await client.get(f"/agents/{ids['first']}/trust-history", headers=operator)).raise_for_status().json()
            assert [row["applied_delta"] for row in scores] == ([-3] if outcome == "timeout" else [])
            if outcome == "budget":
                replacement = await accept(client, headers["alternate"], replacements[0])
                (await client.post(f"/stages/{replacement['id']}/failure", headers=headers["alternate"],
                                   json=body | {"version": replacement["version"]})).raise_for_status()
            if outcome == "deadline":
                await asyncio.sleep(1.1)
                reap(database, settings)
            if outcome in {"budget", "deadline"}:
                final = await read(client, operator, run_id)
                assert final["status"] == "failed" and final["report"] is None
                assert final["reason"] == f"RECOVERY_{outcome.upper()}_EXHAUSTED"
                assert sum(row["detail"]["code"] == "RECOVERY_REASSIGNED" for row in final["recovery"]) == 1
            if outcome in {"stop", "cancel"}:
                endpoint = "/admin/network/stop" if outcome == "stop" else f"/admin{path}/cancel"
                (await client.post(endpoint, headers=operator, json={"reason":"operator override"})).raise_for_status()
                if outcome == "stop":
                    (await client.post("/admin/network/resume", headers=operator,
                                       json={"reason":"resume only new work"})).raise_for_status()
                reap(database, settings)
                final = await read(client, operator, run_id)
                assert final["status"] == "cancelled" and final["report"] is None
                assert final["recovery"][-1]["detail"]["code"] == "RECOVERY_TERMINATED"
                assert (await client.post(stage_path + "/failure", headers=headers["first"], json=body)).status_code == 409
            with database.transaction() as session:
                assert session.scalar(select(m.Settlement).where(m.Settlement.stage_id == old["id"])) is not None
            snapshot = result["recovery"][:2]
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as reopened:
            restored = await read(reopened, operator, run_id)
            assert restored["recovery"][:2] == snapshot

    asyncio.run(exercise())


@pytest.mark.parametrize("operation", ["discovery", "validation"])
def test_emergency_stop_serializes_with_worker_mutation(tmp_path: Path, operation: str) -> None:
    async def exercise():
        async with fixture(tmp_path) as (app, client, operator, actors):
            app.state.settings.recovery_enabled = True
            planner = actors[Role.PLANNER]
            if operation == "validation":
                run_id, stage, submission = await prepare_final(client, operator, actors)
                worker_request = client.post(f"/stages/{stage['id']}/submit", headers=planner, json=submission)
            else:
                run_id = await start(client, operator)
                current = (await read(client, operator, run_id))["stages"][0]
                await accept(client, planner, current)
                worker_request = client.get(f"/runs/{run_id}/discovery?role=research", headers=planner)
            worker, stop = await asyncio.gather(
                worker_request, client.post("/admin/network/stop", headers=operator, json={"reason": "Race fixture"}),
            )
            assert stop.raise_for_status().json()["epoch"] == 1
            result = await read(client, operator, run_id)
            assert not result["recovery"]
            if operation == "validation" and worker.status_code == 201:
                assert result["status"] == "completed" and result["report"] is not None
            else:
                assert result["status"] == "cancelled" and result["report"] is None
            controls = (await client.get("/events", headers=operator)).raise_for_status().json()
            stopped = next(row["id"] for row in controls if row["detail"].get("code") == "NETWORK_STOPPED")
            assert not any(row["run_id"] == run_id and row["id"] > stopped and row["detail"].get("code")
                           in {"RUN_COMPLETED", "AGENT_DISCOVERED", "RECOVERY_REASSIGNED"} for row in controls)
    asyncio.run(exercise())
