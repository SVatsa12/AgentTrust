"""Repeatable local evaluation; each configuration owns a temporary runtime."""
import argparse
import json
import os
import platform
import socket
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
from time import monotonic, sleep
from unittest.mock import patch

import httpx

from scripts import start_demo
from scripts.topology import BASIC, COMPETITIVE, ROLE_MODULE, Topology, Worker
from server.app.schemas import Role

try:
    import psutil
except ImportError:
    psutil = None

CASES = ("case-a", "case-b", "case-c", "case-d")


def topology(count: int) -> Topology:
    if count == 3:
        return BASIC
    workers = list(COMPETITIVE.workers)
    for index in range(6, count):
        role = Role.RESEARCH if index % 2 == 0 else Role.REVIEW
        name = ROLE_MODULE[role]
        workers.append(Worker(name=f"{name} {index}", owner=f"Owner {index}", role=role,
                              directory=f"{name}-{index}"))
    return Topology(workers=tuple(workers))


def poll(fetch, check, seconds=120):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        try:
            result = fetch()
            if check(result):
                return result
        except httpx.TransportError:
            pass
        sleep(.1)
    raise TimeoutError("Isolated evaluation polling deadline elapsed")


def events(http: httpx.Client, cursor: int) -> list[dict]:
    result = []
    while True:
        page = http.get("/events", params={"after_id": cursor}).raise_for_status().json()
        result.extend(page)
        if len(page) < 200:
            return result
        cursor = page[-1]["id"]


def inventory(runtime: str, run_ids: list[str]) -> dict:
    with closing(sqlite3.connect(Path(runtime) / "agenttrust.db")) as db:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_keys = db.execute("PRAGMA foreign_key_check").fetchall()
        cross_review = db.execute("""
            SELECT count(*) FROM stages AS r
            JOIN artifacts AS a ON a.id = r.input_artifact_id
            JOIN stages AS s ON a.stage_id = s.id WHERE s.run_id != r.run_id
        """).fetchone()[0]
        duplicate_publication = db.execute("""
            SELECT count(*) FROM (SELECT run_id FROM events
              WHERE json_extract(detail,'$.code')='RUN_COMPLETED' GROUP BY run_id HAVING count(*)>1)
        """).fetchone()[0]
        concurrent_assignments = db.execute("""
            SELECT count(*) FROM (SELECT assignee_id FROM stages
              WHERE status IN ('offered','accepted','submitted') AND assignee_id IS NOT NULL
              GROUP BY assignee_id HAVING count(*)>1)
        """).fetchone()[0]
        incomplete_settlements = db.execute("""
            SELECT count(*) FROM stages s LEFT JOIN settlements t ON s.id=t.stage_id
            WHERE s.status IN ('validated','rejected','cancelled','expired','timed_out') AND t.stage_id IS NULL
        """).fetchone()[0]
        return {"integrity": integrity, "foreign_key_errors": len(foreign_keys), "cross_workflow_reviews": cross_review,
                "duplicate_publications": duplicate_publication, "duplicate_active_assignments_at_end": concurrent_assignments,
                "incomplete_settlements": incomplete_settlements, "observed_runs": len(run_ids)}


def resources(children: list[int]) -> dict | None:
    if psutil is None:
        return None
    snapshots = {}
    for pid in children:
        try:
            child = psutil.Process(pid)
            processes = [child, *child.children(recursive=True)]
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        for process in processes:
            try:
                times = process.cpu_times()
                snapshots[process.pid] = process.memory_info().rss, times.user + times.system
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    return {"observed_processes": len(snapshots), "working_set_bytes": sum(rss for rss, _ in snapshots.values()),
            "cpu_seconds_since_spawn": sum(cpu for _, cpu in snapshots.values())}


def evaluate(count: int, mode: str, workload: list[int], samples: int, recovery: bool = False,
             availability: str = "normal") -> dict:
    started_at = datetime.now(UTC).isoformat()
    with TemporaryDirectory(prefix="agenttrust-p2-") as runtime:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        token = token_urlsafe(48)
        environment = {"HOST": "127.0.0.1", "PORT": str(port), "RUNTIME_DIR": runtime, "DATABASE_URL": "",
                       "OPERATOR_TOKEN": token, "LLM_MODE": mode, "LLM_MODEL": "qwen3:4b",
                       "LLM_OLLAMA_URL": "http://127.0.0.1:11434/api/chat", "LLM_FALLBACK": "true",
                       "LLM_TIMEOUT_SECONDS": "45", "HEARTBEAT_SECONDS": ".5", "EXECUTION_SECONDS": "120",
                       "RECOVERY_ENABLED": str(recovery).lower(), "SERVE_DASHBOARD": "false"}
        stop = Event()
        errors = []
        children = []
        original = subprocess.Popen

        def track(args, *rest, **kwargs):
            child = original(args, *rest, **kwargs)
            if "-m" in args and ("scripts.start_demo" in args or any(str(item).startswith("agents.") for item in args)):
                children.append(child.pid)
            return child

        def launch():
            try:
                start_demo.start_demo(stop, topology=topology(count), ready_event=ready)
            except Exception as failure:
                errors.append(type(failure).__name__)

        ready = Event()
        t = Thread(target=launch)
        with patch.dict(os.environ, environment), patch.object(subprocess, "Popen", track):
            began = monotonic()
            t.start()
            try:
                with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=8, trust_env=False,
                                  headers={"Authorization": "Bearer " + token}) as client:
                    read = lambda path: client.get(path).raise_for_status().json()
                    agents = poll(lambda: read("/admin/dashboard")["agents"],
                                  lambda rows: len(rows) == count and all(row["available"] for row in rows), 45)
                    if not ready.wait(25):
                        raise RuntimeError("Evaluation launcher did not finish readiness")
                    startup_ms = round((monotonic() - began) * 1000)
                    startup_resources = resources(children)
                    assert len({row["fingerprint"] for row in agents}) == count
                    assert len({row["owner_id"] for row in agents}) == count
                    suspended = []
                    if availability != "normal":
                        researchers = sorted((row for row in agents if row["role"] == "research"),
                                             key=lambda row: (-row["trust_score"], row["agent_id"]))
                        targets = researchers[:1] if availability == "preferred-unavailable" else researchers
                        for row in targets:
                            client.post(f"/admin/agents/{row['agent_id']}/suspend",
                                        json={"reason": "Isolated evaluation availability condition"}).raise_for_status()
                            suspended.append(row["agent_id"])
                    batches, all_ids = [], []
                    cursor = 0
                    plan = ([(1, True, "case-a")] + [(1, False, case) for _ in range(samples) for case in CASES]
                            if mode == "ollama" else [(n, False, "case-a") for n in workload for _ in range(samples)])
                    for n, warmup, case in plan:
                        barrier = Barrier(n)
                        began = monotonic()

                        def submit(index):
                            barrier.wait(timeout=10)
                            requested = case if n == 1 else CASES[index % len(CASES)]
                            response = client.post("/runs", json={"case_id": requested, "dataset_version": "v1"})
                            return requested, response.status_code, response.json()

                        with ThreadPoolExecutor(max_workers=n) as pool:
                            submitted = list(pool.map(submit, range(n)))
                        ids = [body["id"] for _, status, body in submitted if status == 201]
                        assert len(ids) == len(set(ids))
                        all_ids.extend(ids)
                        finished = {}
                        deadline = monotonic() + 110
                        poll_statuses = []
                        while len(finished) < len(ids) and monotonic() < deadline:
                            for run_id in set(ids) - finished.keys():
                                response = client.get(f"/runs/{run_id}")
                                if not response.is_success:
                                    poll_statuses.append(response.status_code)
                                    continue
                                row = response.json()
                                if row["status"] not in ("created", "running"):
                                    finished[run_id] = row | {"elapsed_ms": round((monotonic() - began) * 1000)}
                            if len(finished) < len(ids):
                                sleep(.1)
                        rows = events(client, cursor)
                        cursor = rows[-1]["id"] if rows else cursor
                        results = []
                        for requested, status, body in submitted:
                            run_id = body.get("id")
                            related = [row for row in rows if row["run_id"] == run_id] if run_id else []
                            terminal = finished.get(run_id, {})
                            report = terminal.get("report")
                            if report:
                                assert report["case_id"] == requested and report["validation"] == "passed"
                                assert all(item["passed"] for item in terminal["validations"])
                            results.append({"id": run_id, "case": requested, "http_status": status,
                                            "status": terminal.get("status", "deadline" if run_id else "request_rejected"),
                                            "reason": terminal.get("reason"), "elapsed_ms": terminal.get("elapsed_ms"),
                                            "published": bool(report), "validations": [v["passed"] for v in terminal.get("validations", [])],
                                            "ranking_us": [r["detail"]["ranking_us"] for r in related
                                                           if "ranking_us" in r["detail"]],
                                            "assignment_ms": assignment_times(related),
                                            "inference": [dict(agent_id=r["actor_id"], stage_id=r["target_id"],
                                                               **{k: v for k, v in r["detail"].items()
                                                                  if k in {"step", "mode", "model", "attempts"}})
                                                          for r in related if r["detail"].get("code") == "STEP_EXECUTED"],
                                            "trust": [r["detail"] for r in related if r["kind"] == "trust"]})
                        batches.append({"requested": n, "warmup": warmup, "elapsed_ms": round((monotonic() - began) * 1000),
                                        "results": results, "poll_errors": poll_statuses})
                        print(f"P2 {mode} agents={count} requests={n} warmup={warmup} "
                              f"published={sum(row['published'] for row in results)}/{n}", flush=True)
                        if len(finished) < len(ids):
                            break
                    audit = events(client, 0)
                    snapshot = read("/admin/dashboard")
                    assert len(all_ids) == len(set(all_ids))
                    return {"agents": count, "mode": mode, "model": environment["LLM_MODEL"] if mode == "ollama" else None,
                            "recovery": recovery, "started_at": started_at,
                            "availability": availability, "suspended_researchers": suspended,
                            "startup_ms": startup_ms, "registered": sum(row["kind"] == "enrollment" for row in audit),
                            "authenticated": len({row["actor_id"] for row in audit if row["kind"] == "authentication"}),
                            "initial_active_heartbeats": len(agents), "counts": snapshot["workflow_counts"],
                            "initial_resources": startup_resources, "final_resources": resources(children),
                            "database": inventory(runtime, all_ids), "batches": batches}
            finally:
                stop.set()
                t.join(35)
                if t.is_alive() or errors:
                    raise RuntimeError(f"Isolated launcher failed or did not stop: {errors}")


def assignment_times(rows: list[dict]) -> list[int]:
    offered = {}
    times = []
    for row in rows:
        code = row["detail"].get("code")
        if code == "STAGE_OFFERED":
            offered[row["target_id"]] = datetime.fromisoformat(row["created_at"])
        elif code == "STAGE_ACCEPTED" and row["target_id"] in offered:
            times.append(round((datetime.fromisoformat(row["created_at"]) - offered[row["target_id"]]).total_seconds() * 1000))
    return times


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("deterministic", "ollama"), default="deterministic")
    parser.add_argument("--agents", type=int, choices=(3, 6, 10, 20), nargs="+", default=[6])
    parser.add_argument("--workload", type=int, choices=(1, 2, 5, 10), nargs="+", default=[1])
    parser.add_argument("--samples", type=int, choices=range(1, 11), default=1)
    parser.add_argument("--recovery", action="store_true")
    parser.add_argument("--availability", choices=("normal", "preferred-unavailable", "no-researcher"), default="normal")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = {"git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
              "timestamp": datetime.now(UTC).isoformat(), "platform": platform.platform(), "python": platform.python_version(),
              "dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], text=True)), "configurations": []}
    for count in args.agents:
        output["configurations"].append(evaluate(count, args.mode, args.workload, args.samples, args.recovery, args.availability))
        args.output.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
