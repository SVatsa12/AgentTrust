"""Run controlled recovery fixtures using real loopback workers and temporary state."""
import argparse
import json
import os
import socket
import subprocess
from datetime import datetime
from collections.abc import Callable
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from unittest.mock import patch

import httpx

from sdk.client import APIError, AgentClient
from sdk.crypto import load_key
from scripts import start_demo
from scripts.topology import BASIC, COMPETITIVE
from server.app.validator import load_cases

SCENARIOS = {
    "research_exit": ("research", "exit"),
    "research_timeout": ("research", "timeout"),
    "incorrect_research": ("research", "incorrect"),
    "review_exit": ("review", "exit"),
    "review_timeout": ("review", "timeout"),
    "incorrect_review": ("review", "incorrect"),
    "exhausted": ("research", "exhausted"),
    "unavailable": ("research", "unavailable"),
    "stop": ("research", "stop"),
    "cancel": ("research", "cancel"),
}


def wait_for(read, ready, timeout: int = 110):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        try:
            value = read()
            if ready(value):
                return value
        except httpx.TransportError:
            pass
        sleep(.08)
    raise RuntimeError("Timed out waiting for the isolated recovery fixture")


def elapsed_ms(start: str, end: str) -> int:
    return round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() * 1000)


def submit_stale(url: str, runtime: Path, roster: list[dict], stage: dict) -> int | None:
    name = next(row["name"] for row in roster if row["agent_id"] == stage["assignee_id"])
    directory = next(worker.directory for worker in COMPETITIVE.workers if worker.name == name)
    old = AgentClient(url, load_key(runtime / "agents" / directory))
    try:
        _, cases = load_cases()
        rows = [{key: getattr(source, key) for key in ("company_id", "source_id", "capacity_mw", "energy_mwh", "hours")}
                | {"capacity_factor_pct": value}
                for source, value in zip(cases["case-a"], ("50.00", "45.00", "40.00", "35.00", "30.00"), strict=True)]
        old.submit(stage | {"version": stage["version"] - 1}, {"case_id": "case-a", "rows": rows})
    except APIError as exc:
        return exc.status
    finally:
        old.http.close()
    return None


def verify(scenario: str, mode: str, *, inspect: Callable[[str, str, dict], None] | None = None,
           baseline: str | None = None) -> dict:
    role, fault = SCENARIOS[scenario]
    topology = BASIC if baseline == "basic" else COMPETITIVE
    if baseline is not None and (mode != "deterministic" or fault not in {"exit", "incorrect"}):
        raise ValueError("The recovery-disabled comparator supports deterministic worker exit and incorrect work")
    with TemporaryDirectory(prefix="agenttrust-p1-") as temporary:
        runtime = Path(temporary)
        marker = runtime / "fault.json"
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        url, token = f"http://127.0.0.1:{port}", token_urlsafe(48)
        env = {
            "HOST": "127.0.0.1", "PORT": str(port), "RUNTIME_DIR": str(runtime), "DATABASE_URL": "",
            "OPERATOR_TOKEN": token, "LLM_MODE": mode, "LLM_MODEL": "qwen3:4b", "LLM_FALLBACK": "true",
            "HEARTBEAT_SECONDS": ".3", "RECOVERY_ENABLED": "true", "RECOVERY_SECONDS": "90",
            "RECOVERY_HEARTBEAT_SECONDS": "9" if fault == "timeout" else "3",
            "RECOVERY_TOTAL_LIMIT": "0" if fault == "exhausted" else "3",
            "EXECUTION_SECONDS": "3" if fault == "timeout" else "95", "SERVE_DASHBOARD": "false",
        }
        if baseline is not None:
            env.update(RECOVERY_ENABLED="false", EXECUTION_SECONDS="8")
        original = subprocess.Popen
        module = "agents.researcher" if role == "research" else "agents.reviewer"

        def inject(args, *values, **options):
            if isinstance(args, list) and args[1:3] == ["-m", module]:
                args = [args[0], "-m", "scripts.recovery_fixture_worker", role, fault, str(marker), mode, *args[3:]]
            return original(args, *values, **options)

        stopping = Event()
        started = Event()
        errors = []

        def launch():
            try:
                start_demo.start_demo(stopping, topology=topology, dashboard=inspect is not None, ready_event=started)
            except Exception as exc:
                errors.append(exc)

        with (patch.dict(os.environ, env), patch.object(subprocess, "Popen", inject),
              patch.object(start_demo.webbrowser, "open", return_value=True)):
            launcher = Thread(target=launch)
            launcher.start()
            try:
                with httpx.Client(base_url=url, timeout=5, trust_env=False,
                                  headers={"Authorization": "Bearer " + token}) as client:
                    read = lambda path: client.get(path).raise_for_status().json()
                    ready = wait_for(lambda: read("/admin/dashboard"), lambda value:
                                     len(value["agents"]) == len(topology.workers) and
                                     all(row["available"] for row in value["agents"]), 30)
                    if not started.wait(25):
                        raise RuntimeError("Recovery fixture launcher did not finish readiness")
                    if fault == "unavailable":
                        researchers = sorted(row["agent_id"] for row in ready["agents"] if row["role"] == "research")
                        for agent_id in researchers[1:]:
                            client.post(f"/admin/agents/{agent_id}/suspend", json={"reason": "Isolated eligibility fixture"}).raise_for_status()
                    began = monotonic()
                    run_id = client.post("/runs", json={"case_id": "case-a", "dataset_version": "v1"}).raise_for_status().json()["id"]
                    path = f"/runs/{run_id}"
                    control = None
                    stale = None
                    if scenario == "research_exit" and baseline is None:
                        during = wait_for(lambda: read(path), lambda row: any(
                            event["detail"]["code"] == "RECOVERY_REASSIGNED" for event in row["recovery"]))
                        assert during["status"] == "running" and during["report"] is None
                        lost = json.loads(marker.read_text(encoding="utf-8"))
                        revoked = next(stage for stage in during["stages"] if stage["id"] == lost["stage_id"])
                        before = read(f"/agents/{revoked['assignee_id']}/trust-history")
                        stale = submit_stale(url, runtime, ready["agents"], revoked)
                        assert stale == 409 and read(f"/agents/{revoked['assignee_id']}/trust-history") == before
                        after = read(path)
                        assert after["status"] == "running" and after["report"] is None
                    if fault in {"stop", "cancel"}:
                        observed = wait_for(lambda: read(path), lambda row: any(
                            item["detail"]["code"] == "RECOVERY_REASSIGNED" for item in row["recovery"]))
                        replacement = next(item["target_id"] for item in observed["recovery"]
                                           if item["detail"]["code"] == "RECOVERY_REASSIGNED")
                        step = "INFERENCE_STARTED" if mode == "ollama" else "STAGE_ACCEPTED"
                        wait_for(lambda: read("/events"), lambda events: any(
                            item["target_id"] == replacement and item["detail"].get("code") == step for item in events))
                        destination = "/admin/network/stop" if fault == "stop" else f"/admin{path}/cancel"
                        control = client.post(destination, json={"reason": "Isolated recovery control verification"}).raise_for_status().json()
                    run = wait_for(lambda: read(path), lambda value: value["status"] not in {"running", "created"})
                    total_ms = round((monotonic() - began) * 1000)
                    assert run["id"] == run_id
                    fault_row = json.loads(marker.read_text(encoding="utf-8"))
                    failed = next(stage for stage in run["stages"] if stage["id"] == fault_row["stage_id"])
                    events = [item for item in read("/events") if item["run_id"] == run_id]
                    terminal = next(item for item in reversed(events)
                                    if item["detail"].get("code") in {"RUN_CANCELLED", "RUN_FAILED", "RUN_COMPLETED"})
                    if baseline is not None:
                        assert run["status"] == "failed" and not run["report"] and not run["recovery"]
                        return {"scenario": scenario, "topology": baseline, "mode": mode, "recovery_enabled": False,
                                "run_id": run_id, "result": run["status"], "reason": run["reason"],
                                "published": False, "terminal_event_id": terminal["id"], "workflow_ms": total_ms}
                    first = next(item for item in run["recovery"]
                                 if item["detail"]["code"] in {"RECOVERY_STARTED", "RECOVERY_BLOCKED"})
                    replacements = [item for item in run["recovery"] if item["detail"]["code"] == "RECOVERY_REASSIGNED"]
                    expected = "cancelled" if control else "failed" if fault in {"exhausted", "unavailable"} else "completed"
                    assert run["status"] == expected and (run["report"] is not None) == (expected == "completed"), run
                    if fault in {"unavailable", "exhausted"}:
                        assert run["reason"] == {"unavailable": "RECOVERY_NO_ELIGIBLE_REPLACEMENT",
                                                 "exhausted": "RECOVERY_BUDGET_EXHAUSTED"}[fault]
                    assert sum(item["detail"].get("code") == "RUN_COMPLETED" for item in events) == int(expected == "completed")
                    classification = {"exit": "HEARTBEAT_EXPIRED", "timeout": "ASSIGNMENT_TIMEOUT",
                                      "incorrect": "INCORRECT_RESEARCH" if role == "research" else "INCORRECT_REVIEW"}
                    assert first["detail"]["reason"] == classification.get(fault, "HEARTBEAT_EXPIRED")
                    decisions = read(path + "/decisions")
                    steps = [item for item in events if item["detail"].get("code") == "STEP_EXECUTED"]
                    if replacements:
                        replacement = replacements[0]
                        ranking = next(item for item in decisions if item["id"] == replacement["detail"]["decision_id"])
                        assert ranking["chosen_id"] == replacement["detail"]["agent_id"] != failed["assignee_id"]
                        assert next(item["agent_id"] for item in ranking["candidates"] if item["eligible"]) == ranking["chosen_id"]
                        if control:
                            assert not any(item["target_id"] == replacement["target_id"] for item in steps)
                            assert not any(item["detail"].get("code") == "RECOVERY_REASSIGNED" and
                                           item["id"] > control["event_id"] for item in events)
                        else:
                            replacement_step = next(item for item in steps if item["target_id"] == replacement["target_id"])
                            assert replacement_step["actor_id"] == ranking["chosen_id"]
                            assert replacement_step["detail"]["mode"] == ("llm" if mode == "ollama" else "deterministic")
                    artifacts = read(f"/admin{path}/artifacts")
                    if fault == "incorrect":
                        invalid = next(item for item in artifacts if item["stage_id"] == failed["id"])
                        assert invalid["status"] == "rejected"
                        receipt = read(f"/agents/{failed['assignee_id']}/trust-history")
                        assert [(item["old_score"], item["new_score"]) for item in receipt] == [(50, 40)]
                        if role == "research":
                            assert run["report"]["summary"]["research_artifact_id"] != invalid["id"]
                    if role == "review" and expected == "completed":
                        research = [item for item in artifacts if item["role"] == "research"]
                        assert len(research) == 1 and run["report"]["summary"]["research_artifact_id"] == research[0]["id"]
                    after_control = None
                    if control:
                        cancelled = next(stage for stage in run["stages"] if stage["id"] == replacements[0]["target_id"])
                        history = read(f"/agents/{cancelled['assignee_id']}/trust-history")
                        if fault == "stop":
                            assert submit_stale(url, runtime, ready["agents"], cancelled) == 403
                            client.post("/admin/network/resume", json={"reason": "Verify old epoch stays fenced"}).raise_for_status()
                        after_control = submit_stale(url, runtime, ready["agents"], cancelled)
                        assert after_control == 409 and read(f"/agents/{cancelled['assignee_id']}/trust-history") == history
                        assert read(path)["status"] == "cancelled" and not read(path)["report"]
                        assert not any(row["detail"].get("code") == "RECOVERY_REASSIGNED" and row["id"] > control["event_id"]
                                       for row in read(path)["recovery"])
                        if fault == "stop" and inspect is not None:
                            client.post("/admin/network/stop", json={"reason": "Show the stopped state in Chrome"}).raise_for_status()
                    if inspect is not None:
                        inspect(url, token, run)
                    return {
                        "scenario": scenario, "mode": mode, "run_id": run_id, "result": run["status"],
                        "reason": run["reason"], "published": bool(run["report"]), "stale_status": stale,
                        "stale_while_running": stale is not None,
                        "late_after_control_status": after_control,
                        "fault": fault_row, "recovery": run["recovery"],
                        "decisions": [row for row in decisions if row["id"] in
                                      {entry["detail"].get("decision_id") for entry in run["recovery"]}],
                        "steps": [{"event_id": row["id"], "agent_id": row["actor_id"], "stage_id": row["target_id"],
                                   **{key: value for key, value in row["detail"].items() if key != "draft"}} for row in steps],
                        "control": control, "artifacts": [{key: item[key] for key in ("id", "stage_id", "role", "status", "sha256")}
                                                         for item in artifacts],
                        "detection_ms": elapsed_ms(fault_row["observed_at"], first["created_at"]),
                        "rediscovery_ms": elapsed_ms(first["created_at"], replacements[0]["created_at"]) if replacements else None,
                        "replacement_accept_ms": next((elapsed_ms(first["created_at"], item["created_at"]) for item in events
                            if replacements and item["target_id"] == replacements[0]["target_id"]
                            and item["detail"].get("code") == "STAGE_ACCEPTED"), None),
                        "recovery_ms": elapsed_ms(first["created_at"], terminal["created_at"]),
                        "workflow_ms": total_ms,
                    }
            finally:
                stopping.set()
                launcher.join(35)
                if launcher.is_alive() or errors:
                    raise RuntimeError(f"Recovery fixture launcher did not shut down cleanly: {errors}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("deterministic", "ollama"), default="deterministic")
    parser.add_argument("--scenario", choices=SCENARIOS, action="append")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--baseline", choices=("basic", "competitive"), help="Disable recovery for comparison")
    parser.add_argument("--browser", action="store_true", help="Inspect the selected verification scenarios in Chrome")
    args = parser.parse_args()
    if args.browser and (not args.scenario or set(args.scenario) - {"incorrect_research", "exhausted", "stop"}):
        parser.error("--browser requires explicit incorrect_research, exhausted or stop scenarios")
    if args.baseline and (args.browser or args.mode != "deterministic" or not args.scenario or
                          set(args.scenario) - {"research_exit", "review_exit", "incorrect_research", "incorrect_review"}):
        parser.error("--baseline requires explicit deterministic exit or incorrect-work scenarios")

    def browser(url: str, token: str, run: dict) -> None:
        subprocess.run(["node", "tests/recovery-smoke.mjs"], cwd=Path(__file__).resolve().parents[1] / "dashboard",
                       env=os.environ | {"RECOVERY_TEST_URL": url, "RECOVERY_TEST_TOKEN": token,
                                         "RECOVERY_TEST_RUN": run["id"], "RECOVERY_TEST_STATUS": run["status"]},
                       check=True, timeout=90)

    results = []
    for scenario in args.scenario or SCENARIOS:
        result = verify(scenario, args.mode, inspect=browser if args.browser else None, baseline=args.baseline)
        results.append(result)
        print("RECOVERY_VERIFIED " + json.dumps({key: result.get(key) for key in (
            "scenario", "mode", "run_id", "result", "stale_status", "detection_ms", "rediscovery_ms",
            "replacement_accept_ms", "recovery_ms", "workflow_ms")}), flush=True)
        if args.output:
            args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
