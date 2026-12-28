import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from agents.reviewer import evaluate
from server.app import models as m
from server.app.config import Settings
from server.app.identity import POLICIES
from server.app.main import create_app
from server.app.schemas import Role
from server.app.security import issue_token


@asynccontextmanager
async def fixture(tmp_path: Path) -> AsyncIterator[tuple]:
    config = Settings(runtime_dir=tmp_path)
    app = create_app(config)
    operator = {"Authorization": "Bearer " + config.operator_token.get_secret_value()}
    actors = {}
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        with app.state.database.transaction() as session:
            for index, (role, (capabilities, permissions)) in enumerate(POLICIES.items()):
                identifier = str(index) * 64
                owner = f"owner-{index}"
                session.add(m.Owner(id=owner, display_name=owner))
                session.flush()
                session.add(m.Agent(id=identifier, name=role, owner_id=owner, public_key=bytes([index])*32,
                                    capabilities=capabilities, permissions=permissions, last_seen=m.utc_now()))
                actors[role] = {"Authorization": "Bearer " + issue_token(config, identifier)[0]}
        yield app, client, operator, actors


async def start(client: httpx.AsyncClient, operator: dict, case: str = "case-a") -> str:
    response = await client.post("/runs", headers=operator, json={"case_id": case, "dataset_version": "v1"})
    return response.raise_for_status().json()["id"]


async def read(client: httpx.AsyncClient, operator: dict, run_id: str) -> dict:
    return (await client.get(f"/runs/{run_id}", headers=operator)).raise_for_status().json()


async def accept(client: httpx.AsyncClient, headers: dict, stage: dict) -> dict:
    return (await client.post(f"/stages/{stage['id']}/accept", headers=headers,
                              json={"version": stage["version"]})).raise_for_status().json()


def test_permissions_suspension_and_restore(tmp_path: Path) -> None:
    async def exercise() -> None:
        async with fixture(tmp_path) as (_, client, operator, actors):
            run_id = await start(client, operator)
            planner = actors[Role.PLANNER]
            stage = (await read(client, operator, run_id))["stages"][0]
            actor_id = stage["assignee_id"]
            reason = {"reason": "operator test"}
            endpoints = [f"/admin/runs/{run_id}/cancel", f"/admin/agents/{actor_id}/suspend",
                         f"/admin/agents/{actor_id}/restore", "/admin/network/stop", "/admin/network/resume"]
            for path in endpoints:
                assert (await client.post(path, json=reason)).status_code == 401
                assert (await client.post(path, headers=planner, json=reason)).status_code == 401
            suspended = (await client.post(endpoints[1], headers=operator,
                                           json=reason)).raise_for_status().json()
            assert suspended["cancelled_runs"] == [run_id]
            assert (await client.post(f"/stages/{stage['id']}/accept", headers=planner,
                                      json={"version": stage["version"]})).status_code == 403
            assert (await client.get("/agents/me/control", headers=planner)).json()["agent_status"] == "suspended"
            unavailable = await start(client, operator)
            decisions = (await client.get(f"/runs/{unavailable}/decisions",
                                          headers=operator)).raise_for_status().json()
            row = next(candidate for candidate in decisions[0]["candidates"] if candidate["agent_id"] == actor_id)
            assert "AGENT_SUSPENDED" in row["reasons"] and not row["eligible"]
            restored = (await client.post(endpoints[2], headers=operator, json=reason)).raise_for_status().json()
            assert restored["status"] == "active" and restored["cancelled_runs"] == []
            (await client.post("/agents/heartbeat", headers=planner)).raise_for_status()
            fresh = await start(client, operator)
            assert (await read(client, operator, fresh))["stages"][0]["assignee_id"] == actor_id
            assert (await read(client, operator, run_id))["status"] == "cancelled"
            assert (await client.get(f"/agents/{actor_id}/trust-history", headers=operator)).json() == []

    asyncio.run(exercise())


def test_stop_persists_resume_allows_only_new_epoch(tmp_path: Path) -> None:
    async def exercise() -> None:
        async with fixture(tmp_path) as (app, client, operator, actors):
            run_id = await start(client, operator)
            stage = (await read(client, operator, run_id))["stages"][0]
            planner = actors[Role.PLANNER]
            accepted = await accept(client, planner, stage)
            query = {"stage_id": accepted["id"], "version": accepted["version"]}
            assert (await client.get("/agents/me/control", params=query, headers=planner)).json()["stage_current"]
            stopped = (await client.post("/admin/network/stop", headers=operator,
                                         json={"reason": "pause operations"})).raise_for_status().json()
            assert stopped["epoch"] == 1 and stopped["cancelled_runs"] == [run_id]
            snapshot = (await client.get("/admin/dashboard", headers=operator)).raise_for_status().json()
            assert snapshot["network"] == {"status": "stopped", "epoch": 1}
            assert snapshot["stop_cancelled_runs"] == [run_id]
            assert snapshot["stop_event_id"] == stopped["event_id"]
            stop_events = (await client.get("/events", headers=operator)).raise_for_status().json()
            cancelled = next(item for item in stop_events if item["run_id"] == run_id
                             and item["detail"]["code"] == "RUN_CANCELLED")
            print(f"STOP_EVIDENCE stop_event_id={stopped['event_id']}, cancel_event_id={cancelled['id']}, "
                  f"status=cancelled, run_epoch=0, stop_epoch={stopped['epoch']}", flush=True)
            duplicate = (await client.post("/admin/network/stop", headers=operator,
                                           json={"reason": "repeat"})).raise_for_status().json()
            assert not duplicate["changed"] and duplicate["epoch"] == 1
            assert (await client.post("/runs", headers=operator,
                                      json={"case_id": "case-a", "dataset_version": "v1"})).status_code == 409
            control = (await client.get("/agents/me/control", params=query, headers=planner)).json()
            assert control["status"] == "stopped" and control["stage_current"] is False
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            assert (await client.get("/agents/me/control", headers=planner)).json()["status"] == "stopped"
            resumed = (await client.post("/admin/network/resume", headers=operator,
                                          json={"reason": "inspection complete"})).raise_for_status().json()
            assert resumed["epoch"] == 1 and resumed["status"] == "running"
            old = await read(client, operator, run_id)
            new = await read(client, operator, await start(client, operator))
            assert old["status"] == "cancelled" and old["epoch"] == 0
            assert new["status"] == "running" and new["epoch"] == 1
            assert (await client.post(f"/stages/{accepted['id']}/progress", headers=planner,
                                      json={"step": "planning", "mode": "deterministic"})).status_code == 409
            assert (await client.post(f"/runs/{run_id}/delegate", headers=planner,
                                      json={"role": "research"})).status_code == 409

    asyncio.run(exercise())


def test_inference_progress_is_scoped_and_persisted(tmp_path: Path) -> None:
    async def exercise() -> None:
        async with fixture(tmp_path) as (_, client, operator, actors):
            run_id = await start(client, operator)
            planner = actors[Role.PLANNER]
            stage = await accept(client, planner, (await read(client, operator, run_id))["stages"][0])
            path = f"/stages/{stage['id']}"
            started = {"step": "planning", "mode": "llm", "phase": "started", "model": "qwen3:4b"}
            finished = {"step": "planning", "mode": "llm", "model": "qwen3:4b",
                        "attempts": [{"outcome": "accepted", "elapsed_ms": 10}],
                        "plan": {"case_id": "case-a", "stages": ["research", "review"], "focus_company_id": "cedar"}}
            assert (await client.post(path + "/progress", headers=actors[Role.REVIEW], json=started)).status_code == 403
            assert (await client.post(path + "/progress", headers=planner, json=finished)).status_code == 422
            assert (await client.post(path + "/progress", headers=planner, json=started)).is_success
            outside = finished | {"plan": finished["plan"] | {"focus_company_id": "other"}}
            assert (await client.post(path + "/progress", headers=planner, json=outside)).status_code == 422
            assert (await client.post(path + "/progress", headers=planner, json=finished)).is_success
            recorded = (await client.get(path + "/input", headers=planner)).raise_for_status().json()
            assert recorded["plan"] == finished["plan"]
            assert "sources" not in recorded and all("source_text" not in item for item in recorded["companies"])
            assert (await client.post(f"/admin/runs/{run_id}/cancel", headers=operator,
                                      json={"reason": "cancel inference"})).is_success
            assert (await client.post(path + "/progress", headers=planner, json=finished)).status_code == 409
    asyncio.run(exercise())


async def prepare_final(client: httpx.AsyncClient, operator: dict, actors: dict) -> tuple:
    run_id = await start(client, operator)
    planner = actors[Role.PLANNER]
    root = await accept(client, planner, (await read(client, operator, run_id))["stages"][0])
    artifacts = {}
    for role in (Role.RESEARCH, Role.REVIEW):
        assigned = (await client.post(f"/runs/{run_id}/delegate", headers=planner,
                                      json={"role": role})).raise_for_status().json()
        actor = actors[role]
        stage = await accept(client, actor, assigned)
        path = f"/stages/{stage['id']}"
        inputs = (await client.get(path + "/input", headers=actor)).raise_for_status().json()
        if role == Role.REVIEW:
            payload = evaluate(inputs)
        else:
            keys = ("company_id", "capacity_mw", "energy_mwh", "hours", "source_id")
            factors = ("50.00", "45.00", "40.00", "35.00", "30.00")
            payload = {"case_id": "case-a", "rows": [
                {key: source[key] for key in keys} | {"capacity_factor_pct": value}
                for source, value in zip(inputs["sources"], factors, strict=True)
            ]}
        artifacts[role] = (await client.post(path + "/submit", headers=actor, json={
            "version": stage["version"], "idempotency_key": stage["id"], "payload": payload,
        })).raise_for_status().json()["id"]
    payload = {"research_artifact_id": artifacts[Role.RESEARCH], "review_artifact_id": artifacts[Role.REVIEW],
               "top_company_id": "aurora", "capacity_factor_pct": "50.00"}
    return run_id, root, {"version": root["version"], "idempotency_key": "final", "payload": payload}


async def verify_order(tmp_path: Path, ordering: str) -> None:
    async with fixture(tmp_path) as (_, client, operator, actors):
        run_id, stage, submission = await prepare_final(client, operator, actors)
        planner = actors[Role.PLANNER]

        async def submit() -> httpx.Response:
            return await client.post(f"/stages/{stage['id']}/submit", headers=planner, json=submission)

        async def cancel() -> httpx.Response:
            return await client.post(f"/admin/runs/{run_id}/cancel", headers=operator,
                                     json={"reason": "test commit ordering"})

        if ordering == "concurrent":
            submitted, cancelled = await asyncio.gather(submit(), cancel())
        elif ordering == "cancel first":
            cancelled, submitted = await cancel(), await submit()
        else:
            submitted, cancelled = await submit(), await cancel()

        row = await read(client, operator, run_id)
        inspection = (await client.get(f"/admin/runs/{run_id}/artifacts", headers=operator)).raise_for_status().json()
        scores = {item["name"]: item["trust_score"] for item in
                  (await client.get("/agents", headers=operator)).raise_for_status().json()}
        assert scores["research"] == scores["review"] == 55
        if submitted.status_code == 201:
            assert cancelled.status_code == 409 and row["status"] == "completed"
            assert len(inspection) == 3 and row["report"] and scores["planner"] == 55
            event_code = "RUN_ALREADY_TERMINAL"
        else:
            assert submitted.status_code == 409 and cancelled.status_code == 200
            assert row["status"] == "cancelled" and len(inspection) == 2 and row["report"] is None
            assert scores["planner"] == 50 and (await cancel()).json()["changed"] is False
            event_code = "OPERATOR_RUN_CANCELLED"
        events = (await client.get("/events", headers=operator)).raise_for_status().json()
        cancellation_event = next(event for event in events if event["id"] == cancelled.json()["event_id"])
        assert cancellation_event["detail"]["code"] == event_code
        assert (await submit()).status_code == 409
        print(f"CONTROL_EVIDENCE {ordering}: submit={submitted.status_code}, cancel={cancelled.status_code}, "
              f"status={row['status']}, planner={scores['planner']}, artifacts={len(inspection)}, "
              f"event_id={cancellation_event['id']}, code={event_code}, run_epoch={row['epoch']}", flush=True)


def test_cancel_first(tmp_path: Path) -> None:
    asyncio.run(verify_order(tmp_path, "cancel first"))


def test_completion_first(tmp_path: Path) -> None:
    asyncio.run(verify_order(tmp_path, "completion first"))


def test_concurrent_submit_and_cancel(tmp_path: Path) -> None:
    asyncio.run(verify_order(tmp_path, "concurrent"))


def test_agent_discards_result_after_control_changes(tmp_path: Path) -> None:
    from sdk.agent import Agent

    requests: list[str] = []

    def work(client, stage):
        requests.append("worker returned")
        return {"result": "late"}

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        assert request.url.path == "/agents/me/control"
        assert request.url.params.get("stage_id") == "stage"
        assert request.url.params.get("version") == "2"
        return httpx.Response(200, json={"stage_current": "worker returned" not in requests})

    agent = Agent("Planner", "http://test", tmp_path, 1, handler=work)
    agent.client.http.close()
    with httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond)) as http:
        agent.client.http = http
        agent.client.token = "test-only"
        agent.work({"id": "stage", "version": 2, "status": "accepted"})
    assert requests == ["/agents/me/control", "worker returned", "/agents/me/control"]
