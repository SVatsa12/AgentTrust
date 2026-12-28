import socket
import subprocess
from contextlib import contextmanager
from pathlib import Path
from secrets import token_urlsafe
from threading import Event, Thread
from time import monotonic, sleep

import httpx
import pytest
from pydantic import ValidationError

from scripts.start_demo import start_demo
from scripts.topology import BASIC, COMPETITIVE, Topology, Worker, load_topology
from test_workflow import verify_invalid_research


def poll(read, ready):
    deadline = monotonic() + 25
    while monotonic() < deadline:
        try:
            result = read()
            if ready(result):
                return result
        except httpx.TransportError:
            pass
        sleep(.1)
    pytest.fail("Timed out waiting for isolated competitive demo")


def test_custom_topology_and_worker_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = COMPETITIVE.model_dump(mode="json")
    data["workers"][3].update(mode="ollama", model="qwen3:8b")
    data["workers"][4].update(mode="deterministic")
    path = tmp_path / "topology.json"
    path.write_text(Topology.model_validate(data).model_dump_json(), encoding="utf-8")
    workers = load_topology(str(path)).workers
    monkeypatch.setenv("LLM_MODE", "ollama")
    monkeypatch.setenv("LLM_MODEL", "qwen3:4b")
    assert workers[0].model_environment()["LLM_MODEL"] == "qwen3:4b"
    assert workers[3].model_environment()["LLM_MODEL"] == "qwen3:8b"
    assert workers[4].model_environment()["LLM_MODE"] == "deterministic"
    custom = Topology(workers=(*workers, Worker(name="Reviewer C", owner="Owner G", role="review",
                                                directory="reviewer-c")))
    assert len(custom.workers) == 7


@pytest.mark.parametrize(("field", "value"), [
    ("name", "Researcher A"), ("name", "researcher"), ("owner", "owner b"),
    ("directory", "researcher"), ("directory", "../escaped"), ("directory", "nul"),
])
def test_custom_topology_rejects_identity_conflicts(field: str, value: str) -> None:
    data = COMPETITIVE.model_dump(mode="json")
    data["workers"][3][field] = value
    with pytest.raises(ValidationError):
        Topology.model_validate(data)


@pytest.mark.parametrize("wrong_verdict", [False, True])
def test_validation_outcomes_reorder_competitive_candidates(tmp_path: Path, wrong_verdict: bool) -> None:
    verify_invalid_research(tmp_path, wrong_verdict, competitive=True)


def test_competitive_workers_reuse_identities_and_execute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    config = {"HOST": "127.0.0.1", "PORT": str(port), "RUNTIME_DIR": str(tmp_path), "DATABASE_URL": "",
              "OPERATOR_TOKEN": token_urlsafe(48), "LLM_MODE": "deterministic", "HEARTBEAT_SECONDS": ".3"}
    for key, value in config.items():
        monkeypatch.setenv(key, value)
    original_spawn = subprocess.Popen
    processes = {}

    def track_spawn(args, *positional, **options):
        child = original_spawn(args, *positional, **options)
        if isinstance(args, list) and "--directory" in args:
            processes[Path(args[args.index("--directory") + 1]).name] = child
        return child

    monkeypatch.setattr(subprocess, "Popen", track_spawn)

    @contextmanager
    def launcher(topology: Topology):
        stop = Event()
        errors = []

        def launch():
            try:
                start_demo(stop, topology=topology)
            except Exception as exc:
                errors.append(exc)

        thread = Thread(target=launch)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(30)
        assert not thread.is_alive() and not errors

    with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=2,
                      headers={"Authorization": "Bearer " + config["OPERATOR_TOKEN"]}) as client:
        def directory():
            return client.get("/admin/dashboard").raise_for_status().json()["agents"]

        def ready(count: int):
            return poll(directory, lambda agents: sum(row["available"] for row in agents) == count)

        def complete(case: str):
            run_id = client.post("/runs", json={"case_id": case, "dataset_version": "v1"}).raise_for_status().json()["id"]
            run = poll(lambda: client.get(f"/runs/{run_id}").raise_for_status().json(),
                       lambda row: row["status"] not in {"created", "running"})
            assert run["status"] == "completed" and run["report"]["validation"] == "passed"
            return {row["role"]: row["assignee_id"] for row in run["stages"]}, run_id

        def suspend(agent_id: str):
            client.post(f"/admin/agents/{agent_id}/suspend", json={"reason": "Exercise eligible alternatives"}).raise_for_status()

        # Start on the original topology and earn trust before adding workers.
        with launcher(BASIC):
            original = {row["name"]: row["agent_id"] for row in ready(3)}
            first, first_run = complete("case-a")
            assert set(first.values()) == set(original.values())
            stopped = client.post("/admin/network/stop", json={"reason": "Verify paused topology expansion"})
            stop_event = stopped.raise_for_status().json()["event_id"]

        with launcher(COMPETITIVE):
            poll(lambda: client.get("/events", params={"after_id": stop_event}).raise_for_status().json(),
                 lambda events: {row["actor_id"] for row in events if row["kind"] == "authentication"}
                 == set(original.values()))
            assert {row["agent_id"] for row in directory()} == set(original.values())
            resumed = client.post("/admin/network/resume", json={"reason": "Enroll the waiting challengers"})
            assert resumed.raise_for_status().json()["epoch"] == 1
            agents = {row["name"]: row for row in ready(6)}
            assert len({row["agent_id"] for row in agents.values()}) == 6
            assert len({row["owner_id"] for row in agents.values()}) == 6
            assert {row["owner_display_name"] for row in agents.values()} == {f"Owner {letter}" for letter in "ABCDEF"}
            assert {name: agents[name]["agent_id"] for name in original} == original
            assert all(agents[name]["trust_score"] == 55 for name in original)
            assert client.get(f"/runs/{first_run}").raise_for_status().json()["status"] == "completed"

            assigned, run_id = complete("case-b")
            decisions = client.get(f"/runs/{run_id}/decisions").raise_for_status().json()
            for role, eligible_count in (("research", 3), ("review", 2)):
                decision = next(item for item in decisions if item["role"] == role and item["stage_id"])
                eligible = [candidate for candidate in decision["candidates"] if candidate["eligible"]]
                assert len(eligible) == eligible_count
                assert decision["chosen_id"] == assigned[role] == first[role] == eligible[0]["agent_id"]
                assert eligible[0]["trust_score"] == 55 and all(row["trust_score"] == 50 for row in eligible[1:])

            # Temporarily remove incumbents to let each challenger exercise its production handler.
            suspend(assigned["research"])
            suspend(assigned["review"])
            ready(4)
            alternatives, _ = complete("case-c")
            challengers = {agents[name]["agent_id"] for name in ("Researcher B", "Researcher C")}
            assert alternatives["research"] == min(challengers)
            assert alternatives["review"] == agents["Reviewer B"]["agent_id"]
            suspend(alternatives["research"])
            ready(3)
            final, _ = complete("case-d")
            assert {alternatives["research"], final["research"]} == challengers
            assert len({*(assigned.values()), *(alternatives.values()), *(final.values())}) == 6

            for worker in COMPETITIVE.workers:
                agent = agents.get(worker.name) or agents[worker.existing_name]
                assert agent["role"] == worker.role and agent["fingerprint"] == agent["agent_id"]
                history = client.get(f"/agents/{agent['agent_id']}/trust-history").raise_for_status().json()
                assert history and all(row["agent_id"] == agent["agent_id"] for row in history)
                log = (tmp_path / "agents" / worker.directory / "worker.log").read_text(encoding="utf-8")
                assert f"authenticated as {agent['agent_id']}" in log and "submitted artifact" in log

            for role in ("research", "review"):
                client.post(f"/admin/agents/{first[role]}/restore",
                            json={"reason": "Restore incumbent"}).raise_for_status()
            ready(5)
            departed = next(worker for worker in COMPETITIVE.workers
                            if worker.name in agents and agents[worker.name]["agent_id"] == final["research"])
            processes[departed.directory].terminate()
            remaining = ready(4)
            assert not next(row["online"] for row in remaining if row["agent_id"] == final["research"])
            survived, _ = complete("case-a")
            assert survived["research"] == first["research"]
