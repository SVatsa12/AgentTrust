"""Measure native Ollama workflows in temporary demo runtimes."""
import argparse
import json
import os
import socket
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from urllib.parse import urlsplit

import httpx

from agents.ollama import DEFAULT_URL, MODELS, Ollama
from scripts.start_demo import start_demo


def poll(fetch, ready, timeout: float = 240):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        try:
            result = fetch()
            if ready(result):
                return result
        except httpx.TransportError:
            pass
        sleep(.1)
    raise RuntimeError("Timed out waiting for isolated benchmark state")


def events(client: httpx.Client, cursor: int) -> list[dict]:
    result = []
    while True:
        batch = client.get("/events", params={"after_id": cursor}).raise_for_status().json()
        result.extend(batch)
        if len(batch) < 200:
            return result
        cursor = batch[-1]["id"]


def measure(model: str, endpoint: str, cases: list[str]) -> dict:
    ollama = Ollama(endpoint, model, 45)
    parsed = urlsplit(ollama.url)
    service = f"{parsed.scheme}://{parsed.netloc}"
    with TemporaryDirectory(prefix="agenttrust-ollama-") as runtime, socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        token = token_urlsafe(48)
        os.environ.update(HOST="127.0.0.1", PORT=str(port), RUNTIME_DIR=runtime, DATABASE_URL="",
                          OPERATOR_TOKEN=token, LLM_MODE="ollama", LLM_OLLAMA_URL=endpoint, LLM_MODEL=model,
                          LLM_TIMEOUT_SECONDS="45", EXECUTION_SECONDS="240", HEARTBEAT_SECONDS=".35")
        stop = Event()
        errors: list[Exception] = []

        def launch():
            try:
                start_demo(stop)
            except Exception as error:
                errors.append(error)

        thread = Thread(target=launch)
        thread.start()
        try:
            with (
                httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5, trust_env=False,
                             headers={"Authorization": f"Bearer {token}"}) as app,
                httpx.Client(base_url=service, timeout=30, trust_env=False) as models,
            ):
                def root(case_id: str) -> str:
                    return app.post("/runs", json={"case_id": case_id, "dataset_version": "v1"}).raise_for_status().json()["id"]

                def run_data(run_id: str) -> dict:
                    return app.get(f"/runs/{run_id}").raise_for_status().json()

                def ready_agents():
                    return app.get("/admin/dashboard").raise_for_status().json()["agents"]

                def cold():
                    models.post("/api/generate", json={"model": model, "keep_alive": 0}).raise_for_status()
                    poll(lambda: models.get("/api/ps").raise_for_status().json()["models"],
                         lambda resident: all(row["name"] != model for row in resident), timeout=30)

                def cursor() -> int:
                    return max((row["id"] for row in events(app, 0)), default=0)

                runs = []
                for index, case_id in enumerate(cases):
                    poll(ready_agents, lambda agents: len(agents) == 3 and all(row["available"] for row in agents), timeout=30)
                    if index % 2 == 0:
                        cold()
                    elif not any(row["name"] == model for row in models.get("/api/ps").raise_for_status().json()["models"]):
                        raise RuntimeError("Model was not resident at the start of the warm run")
                    before = cursor()
                    started = monotonic()
                    run_id = root(case_id)
                    result = poll(lambda: run_data(run_id), lambda row: row["status"] not in {"created", "running"})
                    elapsed_ms = round((monotonic() - started) * 1000)
                    related = [row for row in events(app, before) if row["run_id"] == run_id]
                    record = {
                        "case": case_id, "run_id": run_id, "start": "cold" if index % 2 == 0 else "warm",
                        "status": result["status"], "elapsed_ms": elapsed_ms,
                        "published": result["report"] is not None,
                        "validations": [item["passed"] for item in result["validations"]],
                        "steps": [dict(event_id=row["id"], **{k: v for k, v in row["detail"].items() if k != "draft"}) for row in related
                                  if row["detail"].get("code") == "STEP_EXECUTED"],
                    }
                    runs.append(record)
                    print("OLLAMA_WORKFLOW " + json.dumps(record), flush=True)

                controls = []
                for action in ("cancel", "stop"):
                    poll(ready_agents, lambda agents: len(agents) == 3 and all(row["available"] for row in agents), timeout=30)
                    cold()
                    before = cursor()
                    run_id = root(cases[0])
                    started = poll(lambda: events(app, before), lambda rows: any(
                        row["run_id"] == run_id and row["detail"].get("code") == "INFERENCE_STARTED" for row in rows))
                    inference = next(row for row in started if row["detail"].get("code") == "INFERENCE_STARTED")
                    sleep(.25)
                    path = f"/admin/runs/{run_id}/cancel" if action == "cancel" else "/admin/network/stop"
                    control = app.post(path, json={"reason": "Isolated inference benchmark"}).raise_for_status().json()
                    sleep(1)
                    result = run_data(run_id)
                    related = [row for row in events(app, before) if row["run_id"] == run_id]
                    assert result["status"] == "cancelled" and result["report"] is None
                    assert not any(row["detail"].get("code") in {"STEP_EXECUTED", "ARTIFACT_SUBMITTED"} for row in related)
                    control_record = {"action": action, "run_id": run_id, "inference_event_id": inference["id"],
                                      "operator_event_id": control["event_id"], "status": result["status"],
                                      "epoch": result["epoch"], "network_epoch": control["epoch"]}
                    controls.append(control_record)
                    print("OLLAMA_CONTROL " + json.dumps(control_record), flush=True)
                return {"model": model, "runs": runs, "controls": controls}
        finally:
            stop.set()
            thread.join(35)
            if thread.is_alive() or errors:
                raise RuntimeError(f"Isolated launcher did not complete cleanly: {errors}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=sorted(MODELS), action="append", required=True)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--cases", nargs="+", default=["case-a", "case-b", "case-c", "case-d"])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = [measure(model, args.url, args.cases) for model in args.model]
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
