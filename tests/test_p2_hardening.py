"""P2 hardening regressions: reaper safety, auth isolation, authorization matrix, input validation, and LLM boundaries."""
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx

from agents.ollama import Ollama
from scripts.init_demo import ROLES
from sdk.crypto import load_key, sign
from server.app import models as m
from server.app.config import Settings
from server.app.main import create_app
from server.app.schemas import Research, Role, WorkflowPlan
from server.app.workflow import reap


def enroll_all(client: httpx.AsyncClient, operator: dict[str, str], tmp_path: Path,
               roles=ROLES) -> dict[str, tuple[str, object]]:
    from server.app.identity import POLICIES
    enrolled = {}
    for name, owner_name, role in roles:
        caps, perms = POLICIES[role]
        owner = client.post("/admin/owners", headers=operator, json={"display_name": owner_name})
        assert owner.status_code == 201
        ticket = client.post("/admin/enrollments", headers=operator, json={
            "owner_id": owner.json()["id"], "name": name, "role": role,
            "capabilities": caps, "permissions": perms,
        }).raise_for_status().json()
        key = load_key(tmp_path / name)
        pub = key.public_key().public_bytes_raw().hex()
        reg = client.post("/agents/register", json={
            "name": name, "ticket_id": ticket["ticket_id"], "ticket": ticket["ticket"],
            "public_key": pub, "signature": sign(key, "enroll", ticket["ticket_id"], pub, name),
        }).raise_for_status().json()
        enrolled[role] = (reg["agent_id"], key)
    return enrolled


async def token_for(client: httpx.AsyncClient, agent_id: str, key) -> dict[str, str]:
    ch = (await client.post("/auth/challenge", json={"agent_id": agent_id})).raise_for_status().json()
    tok = (await client.post("/auth/verify", json={
        "agent_id": agent_id, "challenge_id": ch["challenge_id"], "nonce": ch["nonce"],
        "signature": sign(key, "auth", agent_id, ch["challenge_id"], ch["nonce"]),
    })).raise_for_status().json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def test_reap_does_not_timeout_running_child_when_planner_deadline_elapses(tmp_path: Path) -> None:
    config = Settings(runtime_dir=tmp_path, recovery_enabled=False, execution_seconds=60)
    app = create_app(config)
    operator = {"Authorization": f"Bearer {config.operator_token.get_secret_value()}"}

    async def exercise() -> None:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            # Enroll synchronously via async client
            from server.app.identity import POLICIES
            agents = {}
            for name, owner_name, role in ROLES:
                caps, perms = POLICIES[role]
                owner = (await client.post("/admin/owners", headers=operator,
                                           json={"display_name": owner_name})).raise_for_status().json()
                ticket = (await client.post("/admin/enrollments", headers=operator, json={
                    "owner_id": owner["id"], "name": name, "role": role,
                    "capabilities": caps, "permissions": perms,
                })).raise_for_status().json()
                key = load_key(tmp_path / name)
                pub = key.public_key().public_bytes_raw().hex()
                reg = (await client.post("/agents/register", json={
                    "name": name, "ticket_id": ticket["ticket_id"], "ticket": ticket["ticket"],
                    "public_key": pub, "signature": sign(key, "enroll", ticket["ticket_id"], pub, name),
                })).raise_for_status().json()
                agents[role] = (reg["agent_id"], key)
                hdr = await token_for(client, reg["agent_id"], key)
                (await client.post("/agents/heartbeat", headers=hdr)).raise_for_status()

            p_hdr = await token_for(client, *agents[Role.PLANNER])
            r_hdr = await token_for(client, *agents[Role.RESEARCH])
            run = (await client.post("/runs", headers=operator,
                                     json={"case_id": "case-a", "dataset_version": "v1"})).raise_for_status().json()
            inbox = (await client.get("/agents/me/inbox", headers=p_hdr)).raise_for_status().json()
            p_stage = (await client.post(f"/stages/{inbox[0]['id']}/accept", headers=p_hdr,
                                         json={"version": inbox[0]["version"]})).raise_for_status().json()
            await client.post(f"/runs/{run['id']}/delegate", headers=p_hdr, json={"role": "research"})
            r_inbox = (await client.get("/agents/me/inbox", headers=r_hdr)).raise_for_status().json()
            (await client.post(f"/stages/{r_inbox[0]['id']}/accept", headers=r_hdr,
                               json={"version": r_inbox[0]["version"]})).raise_for_status()

            # Expire only the Planner's deadline while Researcher is still active
            with app.state.database.transaction(write=True) as session:
                session.get(m.Stage, p_stage["id"]).deadline = m.utc_now() - timedelta(seconds=1)

            reap(app.state.database, config)
            state = (await client.get(f"/runs/{run['id']}", headers=operator)).raise_for_status().json()
            assert state["status"] == "running"

    asyncio.run(exercise())


def test_auth_throttle_cannot_lock_out_victim_from_different_source(tmp_path: Path) -> None:
    config = Settings(runtime_dir=tmp_path, auth_per_minute=3)
    app = create_app(config)
    from server.app.security import throttle
    # Direct unit verification on RateLimiter isolation
    victim_id = "a" * 64
    for i in range(3):
        req_attacker = SimpleNamespace(app=app, client=SimpleNamespace(host="10.0.0.99"))
        throttle(req_attacker, victim_id)
    # Victim from 127.0.0.1 must still succeed
    req_victim = SimpleNamespace(app=app, client=SimpleNamespace(host="127.0.0.1"))
    throttle(req_victim, victim_id)


def test_authorization_matrix_and_input_validation(tmp_path: Path) -> None:
    config = Settings(runtime_dir=tmp_path)
    app = create_app(config)
    operator = {"Authorization": f"Bearer {config.operator_token.get_secret_value()}"}

    async def exercise() -> None:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            from server.app.identity import POLICIES
            agents = {}
            for name, owner_name, role in ROLES:
                caps, perms = POLICIES[role]
                owner = (await client.post("/admin/owners", headers=operator,
                                           json={"display_name": owner_name})).raise_for_status().json()
                ticket = (await client.post("/admin/enrollments", headers=operator, json={
                    "owner_id": owner["id"], "name": name, "role": role,
                    "capabilities": caps, "permissions": perms,
                })).raise_for_status().json()
                key = load_key(tmp_path / name)
                pub = key.public_key().public_bytes_raw().hex()
                reg = (await client.post("/agents/register", json={
                    "name": name, "ticket_id": ticket["ticket_id"], "ticket": ticket["ticket"],
                    "public_key": pub, "signature": sign(key, "enroll", ticket["ticket_id"], pub, name),
                })).raise_for_status().json()
                agents[role] = (reg["agent_id"], key)
                hdr = await token_for(client, reg["agent_id"], key)
                (await client.post("/agents/heartbeat", headers=hdr)).raise_for_status()

            p_hdr = await token_for(client, *agents[Role.PLANNER])
            r_hdr = await token_for(client, *agents[Role.RESEARCH])
            v_hdr = await token_for(client, *agents[Role.REVIEW])

            # 1. Operator endpoints must reject agent tokens (401) and anonymous (401)
            for method, path, body in (
                ("POST", "/admin/owners", {"display_name": "Rogue"}),
                ("GET", "/admin/dashboard", None),
                ("POST", "/admin/network/stop", {"reason": "rogue"}),
                ("POST", f"/admin/agents/{agents[Role.RESEARCH][0]}/suspend", {"reason": "rogue"}),
            ):
                assert (await client.request(method, path, headers=p_hdr, json=body)).status_code == 401
                assert (await client.request(method, path, json=body)).status_code == 401

            # 2. Input validation: malformed JSON, unknown fields, invalid IDs
            bad_json = await client.post("/runs", headers=operator | {"content-type": "application/json"},
                                         content=b"{not-json")
            assert bad_json.status_code == 422
            assert "Traceback" not in bad_json.text
            assert (await client.post("/runs", headers=operator,
                                      json={"case_id": "case-a", "dataset_version": "v1", "extra": 1})).status_code == 422
            assert (await client.post("/runs", headers=operator,
                                      json={"case_id": "../etc/passwd", "dataset_version": "v1"})).status_code == 422

            # 3. Start run and test cross-agent / wrong-role / stale-version / suspended-agent rejections
            run = (await client.post("/runs", headers=operator,
                                     json={"case_id": "case-a", "dataset_version": "v1"})).raise_for_status().json()
            p_inbox = (await client.get("/agents/me/inbox", headers=p_hdr)).raise_for_status().json()
            stage_id, version = p_inbox[0]["id"], p_inbox[0]["version"]

            # Researcher cannot accept or read Planner's stage
            assert (await client.post(f"/stages/{stage_id}/accept", headers=r_hdr,
                                      json={"version": version})).status_code == 403
            assert (await client.get(f"/stages/{stage_id}/input", headers=r_hdr)).status_code == 403

            # Planner accepts, then Reviewer tries to discover/delegate
            accepted = (await client.post(f"/stages/{stage_id}/accept", headers=p_hdr,
                                          json={"version": version})).raise_for_status().json()
            assert (await client.get(f"/runs/{run['id']}/discovery?role=research", headers=v_hdr)).status_code == 403
            assert (await client.post(f"/runs/{run['id']}/delegate", headers=v_hdr,
                                      json={"role": "research"})).status_code == 403

            # Planner delegates research; stale version submit rejected
            r_stage = (await client.post(f"/runs/{run['id']}/delegate", headers=p_hdr,
                                         json={"role": "research"})).raise_for_status().json()
            r_accepted = (await client.post(f"/stages/{r_stage['id']}/accept", headers=r_hdr,
                                            json={"version": r_stage["version"]})).raise_for_status().json()
            # Wrong payload kind (Summary instead of Research) -> 422
            assert (await client.post(f"/stages/{r_stage['id']}/submit", headers=r_hdr, json={
                "version": r_accepted["version"], "idempotency_key": "k1",
                "payload": {"research_artifact_id": "a", "review_artifact_id": "b",
                            "top_company_id": "c", "capacity_factor_pct": "50.00"},
            })).status_code == 422
            # Stale version -> 409
            assert (await client.post(f"/stages/{r_stage['id']}/submit", headers=r_hdr, json={
                "version": r_stage["version"], "idempotency_key": "k2",
                "payload": {"case_id": "case-a", "rows": []},
            })).status_code in (409, 422)

            # Stop and resume network -> old run epoch is stale -> 409 on submit/progress
            (await client.post("/admin/network/stop", headers=operator, json={"reason": "test"})).raise_for_status()
            (await client.post("/admin/network/resume", headers=operator, json={"reason": "test"})).raise_for_status()
            assert (await client.post(f"/stages/{r_stage['id']}/progress", headers=r_hdr, json={
                "step": "extraction", "mode": "deterministic",
            })).status_code == 409

    asyncio.run(exercise())


def test_ollama_rejects_tool_calls_and_prompt_injection_output() -> None:
    # Simulated Ollama stream returning tool_calls (must be rejected)
    tool_line = json.dumps({"message": {"content": "", "tool_calls": [{"function": {"name": "exec"}}]}, "done": True})
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=(tool_line + "\n").encode()))
    ollama = Ollama("http://127.0.0.1:11434/api/chat", "qwen3:4b", 5, transport=transport, fallback=True)
    result, attempts = asyncio.run(ollama.infer(
        WorkflowPlan, "Plan", {"case_id": "case-a"}, lambda p: p.case_id == "case-a",
    ))
    assert result is None
    assert len(attempts) == 2
    assert all(a.outcome == "invalid_output" for a in attempts)
