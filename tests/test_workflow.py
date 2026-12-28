import socket
import asyncio
import json
import sqlite3
from pathlib import Path
from secrets import token_urlsafe
from threading import Event, Thread
from time import monotonic, sleep

import httpx
import pytest

from scripts.start_demo import start_demo
from agents.reviewer import evaluate
from server.app.config import Settings
from server.app.identity import POLICIES
from server.app.main import create_app
from server.app.schemas import Role
from sdk.crypto import fingerprint, load_key, sign
from sdk.client import AgentClient


def test_four_cases_over_real_http(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    token = token_urlsafe(48)
    for key, value in {"HOST": "127.0.0.1", "PORT": str(port), "RUNTIME_DIR": str(tmp_path),
                       "DATABASE_URL": "", "OPERATOR_TOKEN": token, "HEARTBEAT_SECONDS": ".3"}.items():
        monkeypatch.setenv(key, value)
    for key in ("LLM_MODE", "LLM_ENDPOINT", "LLM_MODEL", "LLM_TOKEN", "LLM_OLLAMA_URL", "LLM_TIMEOUT_SECONDS"):
        monkeypatch.delenv(key, raising=False)
    stop = Event()
    errors: list[Exception] = []

    def launch() -> None:
        try:
            start_demo(stop)
        except Exception as exc:
            errors.append(exc)

    launcher = Thread(target=launch)
    launcher.start()
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=1,
                          headers={"Authorization": f"Bearer {token}"}) as operator:
            deadline = monotonic() + 20
            while monotonic() < deadline and launcher.is_alive():
                try:
                    rows = operator.get("/agents").raise_for_status().json()
                    if len(rows) == 3 and all(row["last_seen"] for row in rows):
                        break
                except (httpx.TransportError, httpx.HTTPStatusError):
                    pass
                sleep(.1)
            else:
                pytest.fail(f"Demo did not become ready: {errors}")
            assert [row["trust_score"] for row in rows] == [50] * 3
            gold = json.loads((Path(__file__).resolve().parents[1] / "datasets" /
                               "ground_truth.json").read_text(encoding="utf-8"))
            legacy_duplicate_run = None
            rewarded_cases: set[str] = set()
            duplicates = 0
            after_event = 0
            for case_id, scores, duplicate in [
                ("case-a", 55, False), ("case-a", 55, True), ("case-b", 60, False),
                ("case-c", 65, False), ("case-d", 70, False), ("case-c", 70, True), ("case-d", 70, True),
            ]:
                root = operator.post("/runs", json={"case_id": case_id, "dataset_version": "v1"})
                run_id = root.raise_for_status().json()["id"]
                deadline = monotonic() + 15
                while monotonic() < deadline:
                    run = operator.get(f"/runs/{run_id}").raise_for_status().json()
                    if run["status"] != "running":
                        break
                    sleep(.15)
                assert run["status"] == "completed", run
                assert [(row["company_id"], row["capacity_factor_pct"]) for row in run["report"]["rows"]] == [
                    (row["company_id"], row["capacity_factor_pct"]) for row in gold[case_id]]
                assert len({stage["assignee_id"] for stage in run["stages"]}) == 3
                decisions = operator.get(f"/runs/{run_id}/decisions").raise_for_status().json()
                assert {item["capability"] for item in decisions} == {"plan", "research", "fact_check"}
                assert all(item["chosen_id"] for item in decisions)
                assert any("SAME_OWNER" in candidate["reasons"] for item in decisions
                           for candidate in item["candidates"])
                events = operator.get("/events", params={"after_id": after_event}).raise_for_status().json()
                after_event = events[-1]["id"]
                discoveries = {event["id"]: event for event in events if event["detail"].get("code") == "AGENT_DISCOVERED"}
                for decision in decisions:
                    discovery = discoveries[decision["discovery_event_id"]]
                    assert discovery["detail"]["decision_id"] == decision["id"]
                    assert decision["requester_id"] == discovery["actor_id"]
                    assert decision["requester_type"] == ("operator" if decision["role"] == "planner" else "agent")
                    if decision["role"] != "planner":
                        assert decision["requester_id"] != decision["chosen_id"]
                codes = [e["detail"]["code"] for e in events if e["run_id"] == run_id]
                assert codes.count("ARTIFACT_SUBMITTED") == codes.count("STEP_EXECUTED") == 3
                assert all(e["detail"]["mode"] == "deterministic" for e in events if e["run_id"] == run_id
                           and e["detail"]["code"] == "STEP_EXECUTED")
                profiles = operator.get("/agents").raise_for_status().json()
                assert [row["trust_score"] for row in profiles] == [scores] * 3
                receipts = operator.get("/admin/dashboard/reputation", params={"run_id": run_id}).raise_for_status().json()
                assert len(receipts) == 3
                assert codes.count("REWARD_ALREADY_EARNED") == (3 if duplicate else 0)
                if duplicate:
                    duplicates += 1
                    if case_id == "case-a":
                        legacy_duplicate_run = run_id
                else:
                    rewarded_cases.add(case_id)
                directory = operator.get("/admin/dashboard").raise_for_status().json()["agents"]
                rewards = len(rewarded_cases)
                assert len(directory) == 3
                for agent in directory:
                    assert agent["validated_work"] == rewards + duplicates
                    assert agent["reward_eligible_work"] == rewards
                    assert agent["duplicate_rewards_prevented"] == duplicates
                assert all(receipt["evidence"]["validation_id"] and receipt["run_id"] == run_id
                           and receipt["new_score"] == scores for receipt in receipts)
                assert {(receipt["old_score"], receipt["applied_delta"]) for receipt in receipts} == (
                    {(scores, 0)} if duplicate else {(scores - 5, 5)}
                )
                if case_id == "case-a" and codes.count("REWARD_ALREADY_EARNED") == 0:
                    reviewer_client = AgentClient(str(operator.base_url), load_key(tmp_path / "agents" / "reviewer"))
                    research_stage = next(stage for stage in run["stages"] if stage["role"] == "research")
                    try:
                        response = reviewer_client.request("POST", f"/stages/{research_stage['id']}/ratings",
                                                           authenticated=True, body={
                                                               "ratee_id": research_stage["assignee_id"],
                                                               "score": 5, "note": "Verified against source rows",
                                                           })
                        assert response["score"] == 5
                        assert reviewer_client.profile(research_stage["assignee_id"])["trust_score"] == 55
                    finally:
                        reviewer_client.http.close()
                for row in profiles:
                    history = operator.get(f"/agents/{row['agent_id']}/trust-history").raise_for_status().json()
                    assert 50 + sum(ev["applied_delta"] for ev in history) == scores
                    agent_receipts = operator.get("/admin/dashboard/reputation",
                                                  params={"agent_id": row["agent_id"]}).raise_for_status().json()
                    assert next(receipt for receipt in receipts if receipt["agent_id"] == row["agent_id"]) in agent_receipts
                print("OBSERVED", case_id, run_id, scores, codes.count("REWARD_ALREADY_EARNED"), flush=True)
            # Simulate pre-receipt data after later cases have already raised the live scores to 70.
            assert legacy_duplicate_run is not None
            with sqlite3.connect(tmp_path / "agenttrust.db") as fixture:
                fixture.execute(
                    """UPDATE events SET detail = json_remove(detail, '$.old_score', '$.new_score', '$.evidence')
                       WHERE run_id = ? AND json_extract(detail, '$.code') = 'REWARD_ALREADY_EARNED'""",
                    (legacy_duplicate_run,),
                )
            legacy = operator.get("/admin/dashboard/reputation", params={"run_id": legacy_duplicate_run}).raise_for_status().json()
            assert len(legacy) == 3
            assert all(item["old_score"] == item["new_score"] == 55 and item["evidence"]["validation_id"]
                       for item in legacy)
    finally:
        stop.set()
        launcher.join(timeout=30)
    assert not errors and not launcher.is_alive()


@pytest.mark.parametrize("wrong_verdict", [False, True])
def test_invalid_research_cannot_publish(tmp_path: Path, wrong_verdict: bool) -> None:
    verify_invalid_research(tmp_path, wrong_verdict)


def verify_invalid_research(tmp_path: Path, wrong_verdict: bool, *, competitive: bool = False) -> None:
    config = Settings(runtime_dir=tmp_path)
    app = create_app(config)
    operator = {"Authorization": f"Bearer {config.operator_token.get_secret_value()}"}

    async def scenario() -> None:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            actors = {}
            identities = {}
            participants = [("planner", Role.PLANNER), ("research", Role.RESEARCH), ("review", Role.REVIEW),
                            ("backup", Role.RESEARCH)]
            if competitive:
                participants.extend([("third-research", Role.RESEARCH), ("second-review", Role.REVIEW)])
            for label, role in participants:
                capabilities, permissions = POLICIES[role]
                owner = (await client.post("/admin/owners", headers=operator,
                                           json={"display_name": label})).raise_for_status().json()
                ticket = (await client.post("/admin/enrollments", headers=operator, json={
                    "owner_id": owner["id"], "name": label, "role": role,
                    "capabilities": capabilities, "permissions": permissions,
                })).raise_for_status().json()
                key = load_key(tmp_path / label)
                public = key.public_key().public_bytes_raw()
                identity = fingerprint(public)
                ticket_id = ticket["ticket_id"]
                (await client.post("/agents/register", json={
                    "ticket_id": ticket_id, "ticket": ticket["ticket"], "name": label, "public_key": public.hex(),
                    "signature": sign(key, "enroll", ticket_id, public.hex(), label),
                })).raise_for_status()
                challenge = (await client.post("/auth/challenge", json={"agent_id": identity})).raise_for_status().json()
                fields = identity, challenge["challenge_id"], challenge["nonce"]
                result = (await client.post("/auth/verify", json={
                    "agent_id": identity, "challenge_id": fields[1], "nonce": fields[2],
                    "signature": sign(key, "auth", *fields),
                })).raise_for_status().json()
                identities[label] = identity
                actors[label] = {"Authorization": "Bearer " + result["access_token"]}
                (await client.post("/agents/heartbeat", headers=actors[label])).raise_for_status()

            assert (await client.post("/runs", headers=actors["research"],
                                      json={"case_id": "case-a", "dataset_version": "v1"})).status_code == 401

            root = (await client.post("/runs", headers=operator,
                                      json={"case_id": "case-a", "dataset_version": "v1"})).raise_for_status().json()
            run_url = f"/runs/{root['id']}"
            run = (await client.get(run_url, headers=operator)).raise_for_status().json()
            planner = actors[Role.PLANNER]
            researchers = sorted((label for label, role in participants if role == Role.RESEARCH), key=identities.__getitem__)
            reviewers = sorted((label for label, role in participants if role == Role.REVIEW), key=identities.__getitem__)
            first, alternate = researchers[:2]
            worker = actors[first]
            reviewer = actors[reviewers[0]]
            plan = run["stages"][0]
            plan_url = f"/stages/{plan['id']}"
            assert (await client.post(plan_url + "/accept", headers=worker,
                                      json={"version": plan["version"]})).status_code == 403
            assert (await client.post(run_url + "/delegate", headers=planner,
                                      json={"role": "research"})).status_code == 409
            plan = (await client.post(plan_url + "/accept", headers=planner,
                                      json={"version": plan["version"]})).raise_for_status().json()
            assert (await client.post(run_url + "/delegate", headers=planner,
                                      json={"role": "review"})).status_code == 409
            summary = {"research_artifact_id": "missing", "review_artifact_id": "missing",
                       "top_company_id": "aurora", "capacity_factor_pct": "50.00"}
            assert (await client.post(plan_url + "/submit", headers=planner, json={
                "version": plan["version"], "idempotency_key": "plan", "payload": summary,
            })).status_code == 409
            research = (await client.post(run_url + "/delegate", headers=planner,
                                          json={"role": "research"})).raise_for_status().json()
            assert research["assignee_id"] == identities[first]
            assert (await client.post(run_url + "/delegate", headers=planner,
                                      json={"role": "research"})).status_code == 409
            research_url = f"/stages/{research['id']}"
            research = (await client.post(research_url + "/accept", headers=worker,
                                          json={"version": research["version"]})).raise_for_status().json()
            source = (await client.get(research_url + "/input", headers=worker)).raise_for_status().json()
            fields = ("company_id", "capacity_mw", "energy_mwh", "hours", "source_id")
            rows = [{key: row[key] for key in fields} | {"capacity_factor_pct": percentage}
                    for row, percentage in zip(source["sources"], ["49.00", "45.00", "40.00", "35.00", "30.00"])]
            submission = {"version": research["version"], "idempotency_key": "research",
                          "payload": {"case_id": "case-a", "rows": rows}}
            attempts = await asyncio.gather(*(client.post(research_url + "/submit", headers=worker,
                                                           json=submission) for _ in range(2)))
            assert sorted(item.status_code for item in attempts) == [201, 409]
            review = (await client.post(run_url + "/delegate", headers=planner,
                                        json={"role": "review"})).raise_for_status().json()
            assert review["assignee_id"] == identities[reviewers[0]]
            review_url = f"/stages/{review['id']}"
            review = (await client.post(review_url + "/accept", headers=reviewer,
                                        json={"version": review["version"]})).raise_for_status().json()
            review_inputs = (await client.get(review_url + "/input", headers=reviewer)).raise_for_status().json()
            verdict = evaluate(review_inputs)
            assert verdict["verdict"] == "reject"
            if wrong_verdict:
                verdict["verdict"] = "accept"
            review_request = {"version": review["version"], "idempotency_key": "review", "payload": verdict}
            assert (await client.post(review_url + "/submit", headers=reviewer,
                                      json=review_request | {"payload": verdict | {"artifact_sha256": "0"*64}}
                                      )).status_code == 409
            result = (await client.post(review_url + "/submit", headers=reviewer,
                                        json=review_request)).raise_for_status().json()
            assert result["status"] == ("rejected" if wrong_verdict else "validated")
            run = (await client.get(run_url, headers=operator)).raise_for_status().json()
            assert run["status"] == "failed" and run["report"] is None
            inspection = await client.get(f"/admin{run_url}/artifacts", headers=operator)
            stored = inspection.raise_for_status().json()
            assert len(stored) == 2
            rejected = next(item for item in stored if item["role"] == "research")
            assert rejected["status"] == "rejected"
            assert rejected["payload"]["rows"][0]["capacity_factor_pct"] == "49.00"
            assert (await client.get(f"/admin{run_url}/artifacts", headers=worker)).status_code == 401
            history = (await client.get(f"/agents/{identities[first]}/trust-history",
                                        headers=operator)).raise_for_status().json()
            assert len(history) == 1
            assert (history[0]["old_score"], history[0]["new_score"]) == (50, 40)
            assert {check["reason"] for check in history[0]["evidence"]["failed_checks"]} == {"WRONG_VALUE"}
            reviewer_history = (await client.get(f"/agents/{identities[reviewers[0]]}/trust-history",
                                                 headers=operator)).raise_for_status().json()
            assert reviewer_history[0]["new_score"] == (40 if wrong_verdict else 55)
            replay = await client.post(research_url + "/submit", headers=worker, json=submission)
            assert replay.status_code == 409
            assert (await client.get(f"/agents/{identities[first]}/trust-history",
                                     headers=operator)).json() == history
            assert (await client.post(plan_url + "/submit", headers=planner, json={
                "version": plan["version"], "idempotency_key": "plan", "payload": summary,
            })).status_code == 409
            for headers in actors.values():
                (await client.post("/agents/heartbeat", headers=headers)).raise_for_status()
            new = (await client.post("/runs", headers=operator,
                                     json={"case_id": "case-a", "dataset_version": "v1"})).raise_for_status().json()
            next_url = f"/runs/{new['id']}"
            root_stage = (await client.get(next_url, headers=operator)).raise_for_status().json()["stages"][0]
            (await client.post(f"/stages/{root_stage['id']}/accept", headers=planner,
                               json={"version": root_stage["version"]})).raise_for_status()
            decision = (await client.get(next_url + "/discovery?role=research",
                                         headers=planner)).raise_for_status().json()
            assert decision["chosen_id"] == identities[alternate]
            assert next(c["trust_score"] for c in decision["candidates"] if c["agent_id"] == identities[first]) == 40
            if competitive:
                eligible = [c["agent_id"] for c in decision["candidates"] if c["eligible"]]
                assert eligible == [identities[name] for name in (*researchers[1:], first)]
                next_stage = (await client.post(next_url + "/delegate", headers=planner,
                                                json={"role": "research"})).raise_for_status().json()
                assert next_stage["assignee_id"] == identities[alternate]
                retry_headers = actors[alternate]
                retry_path = f"/stages/{next_stage['id']}"
                accepted = (await client.post(retry_path + "/accept", headers=retry_headers,
                                              json={"version": next_stage["version"]})).raise_for_status().json()
                (await client.post(retry_path + "/submit", headers=retry_headers, json={
                    "version": accepted["version"], "idempotency_key": "valid-alternative",
                    "payload": {"case_id": "case-a", "rows": [rows[0] | {"capacity_factor_pct": "50.00"}, *rows[1:]]},
                })).raise_for_status()
                next_review = (await client.get(next_url + "/discovery?role=review",
                                                headers=planner)).raise_for_status().json()
                selected_reviewer = reviewers[1] if wrong_verdict else reviewers[0]
                assert next_review["chosen_id"] == identities[selected_reviewer]
                scores = {c["agent_id"]: c["trust_score"] for c in next_review["candidates"] if c["eligible"]}
                assert scores == {identities[reviewers[0]]: 40 if wrong_verdict else 55, identities[reviewers[1]]: 50}
                print(f"Competitive review: {reviewers[0]} at {scores[identities[reviewers[0]]]}, "
                      f"{reviewers[1]} at 50; selected {selected_reviewer}.", flush=True)
            review_name = "incorrect approval" if wrong_verdict else "correct rejection"
            alternative = next(c for c in decision["candidates"] if c["agent_id"] == identities[alternate])
            print(f"{review_name}: concurrent submissions HTTP {sorted(r.status_code for r in attempts)}; "
                  f"research {rejected['status']}; run {run['status']}; report absent.")
            print(f"Researcher trust {history[0]['old_score']} -> {history[0]['new_score']}; "
                  f"WRONG_VALUE recorded; duplicate HTTP {replay.status_code}; one trust event. "
                  f"Reviewer trust {reviewer_history[0]['old_score']} -> {reviewer_history[0]['new_score']}. "
                  f"Next discovery selected the alternative at trust {alternative['trust_score']}.", flush=True)

    asyncio.run(scenario())
