import asyncio
import json
from threading import Event
from pathlib import Path

import httpx
import pytest

from agents.ollama import DEFAULT_URL, MAX_RESPONSE_BYTES, Ollama, while_current
from agents.reviewer import Assessment, review
from sdk.client import InferenceCancelled, StageExecutionFailed
from server.app.schemas import Research, Review, WorkflowPlan
from server.app.validator import digest, load_cases, validate_research, validate_review
from server.app.schemas import Role
from test_controls import accept, fixture, read, start


def response(content: dict, *, load_ns: int = 4_000_000) -> httpx.Response:
    data = {"message": {"content": json.dumps(content)}, "done": True, "load_duration": load_ns}
    return httpx.Response(200, content=json.dumps(data) + "\n")


def test_native_schema_retry_and_timing() -> None:
    calls = []
    plan = {"case_id": "case-a", "stages": ["research", "review"], "focus_company_id": "cedar"}

    def transport(request):
        calls.append(request)
        return response(plan | {"focus_company_id": "unknown"} if len(calls) == 1 else plan)

    adapter = Ollama(DEFAULT_URL, "qwen3:4b", 2, transport=httpx.MockTransport(transport))
    result, attempts = asyncio.run(adapter.infer(WorkflowPlan, "Plan", {"case_id": "case-a"},
                                                 lambda value: value.focus_company_id == "cedar"))
    assert result is not None and result.focus_company_id == "cedar"
    assert [attempt.outcome for attempt in attempts] == ["invalid_output", "accepted"]
    assert all(attempt.elapsed_ms >= 0 and attempt.load_ms == 4 for attempt in attempts)
    request = calls[0]
    body = json.loads(request.content)
    assert str(request.url) == DEFAULT_URL and "authorization" not in request.headers
    assert body["format"] == WorkflowPlan.model_json_schema()
    assert body["stream"] is True and "tools" not in body


@pytest.mark.parametrize(("failure", "expected"), [
    ("oversized", "output_limit"), ("timeout", "timeout"), ("unavailable", "unavailable"), ("redirect", "http_error"),
])
def test_native_failures_are_classified(failure: str, expected: str) -> None:
    def transport(request):
        if failure == "oversized":
            return httpx.Response(200, content=b"x" * (MAX_RESPONSE_BYTES + 1))
        if failure == "timeout":
            raise httpx.ReadTimeout("fixture timeout", request=request)
        if failure == "unavailable":
            raise httpx.ConnectError("fixture connection failure", request=request)
        return httpx.Response(302, headers={"Location": "https://example.invalid"})

    adapter = Ollama(DEFAULT_URL, "qwen3:8b", 2, transport=httpx.MockTransport(transport))
    result, attempts = asyncio.run(adapter.infer(Assessment, "Review", {}, lambda _: True))
    assert result is None and [attempt.outcome for attempt in attempts] == [expected]


def test_native_control_interrupts_stream() -> None:
    stopped, closed = Event(), Event()

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"done":false,"message":{"content":"{"}}\n'
            await asyncio.sleep(30)

        async def aclose(self):
            closed.set()

    class Agent:
        stopping = Event()

        def stage_current(self, stage):
            return not stopped.is_set()

        def heartbeat(self):
            stopped.set()

    adapter = Ollama(DEFAULT_URL, "qwen3:4b", 20, transport=httpx.MockTransport(
        lambda _: httpx.Response(200, stream=Stream())))

    async def execute():
        async with asyncio.timeout(3):
            await while_current(Agent(), {}, adapter.infer(Assessment, "Review", {}, lambda _: True))

    with pytest.raises(InferenceCancelled):
        asyncio.run(execute())
    assert closed.is_set()


def test_unavailable_model_with_fallback_disabled_is_classified() -> None:
    from agents.ollama import infer_stage

    class Agent:
        stopping = Event()

        def stage_current(self, stage):
            return True

        def heartbeat(self):
            pass

        def progress(self, *args, **kwargs):
            assert kwargs["phase"] == "started"

    def unavailable(request):
        raise httpx.ConnectError("isolated refused connection", request=request)

    adapter = Ollama(DEFAULT_URL, "qwen3:4b", 2, transport=httpx.MockTransport(unavailable), fallback=False)
    with pytest.raises(StageExecutionFailed, match="MODEL_INFRASTRUCTURE_FAILURE") as failed:
        infer_stage(Agent(), {"id": "stage"}, adapter, "verification", Assessment, "Verify", {}, lambda _: True)
    assert [attempt["outcome"] for attempt in failed.value.evidence["attempts"]] == ["unavailable"]


def test_model_approval_is_submitted_but_cannot_validate_bad_research(monkeypatch: pytest.MonkeyPatch) -> None:
    _, cases = load_cases()
    rows = []
    for source, value in zip(cases["case-a"], ("49.00", "45.00", "40.00", "35.00", "30.00"), strict=True):
        rows.append({key: getattr(source, key)
                     for key in ("company_id", "source_id", "capacity_mw", "energy_mwh", "hours")}
                    | {"capacity_factor_pct": value})
    artifact = Research(case_id="case-a", rows=rows)
    sha = digest(artifact.model_dump())
    posted = []

    class Agent:
        stopping = Event()

        def stage_input(self, stage_id):
            return {"case_id": "case-a", "sources": [source.model_dump() for source in cases["case-a"]],
                    "research": {"id": "research", "sha256": sha, "payload": artifact.model_dump()},
                    "plan": {"focus_company_id": "aurora"}}

        def stage_current(self, stage):
            return True

        def heartbeat(self):
            pass

        def progress(self, stage_id, step, mode, **detail):
            posted.append((step, mode, detail))

    def transport(request):
        payload = json.loads(json.loads(request.content)["messages"][1]["content"])
        assert payload["priority_company"] == "aurora"
        assert "verdict" not in payload["calculator"]
        return response({"verdict": "accept", "failures": []})

    adapter = Ollama(DEFAULT_URL, "qwen3:4b", 2, transport=httpx.MockTransport(transport))
    monkeypatch.setattr("agents.reviewer.configured_ollama", lambda: adapter)
    verdict = Review.model_validate(review(Agent(), {"id": "review"}))
    assert posted[-1][1] == "llm" and verdict.verdict == "accept"
    assert any(not check.passed for check in validate_research(cases["case-a"], artifact))
    assert {check.reason for check in validate_review(cases["case-a"], artifact, verdict,
                                                    artifact_id="research", artifact_digest=sha)
            if not check.passed} == {"WRONG_VERDICT", "CHECKS_MISMATCH"}


async def bad_research_workflow(tmp_path: Path) -> dict:
    """Exercise the real submission gate with an isolated, wrong final row."""
    async with fixture(tmp_path) as (_, client, operator, actors):
        run_id = await start(client, operator)
        planner = actors[Role.PLANNER]
        await accept(client, planner, (await read(client, operator, run_id))["stages"][0])
        research_offer = (await client.post(f"/runs/{run_id}/delegate", headers=planner,
                                            json={"role": "research"})).raise_for_status().json()
        research_stage = await accept(client, actors[Role.RESEARCH], research_offer)
        _, cases = load_cases()
        fields = ("company_id", "source_id", "capacity_mw", "energy_mwh", "hours")
        rows = [{key: getattr(source, key) for key in fields} | {"capacity_factor_pct": factor}
                for source, factor in zip(cases["case-a"], ("50.00", "45.00", "40.00", "35.00", "30.01"), strict=True)]
        (await client.post(f"/stages/{research_stage['id']}/submit", headers=actors[Role.RESEARCH], json={
            "version": research_stage["version"], "idempotency_key": "wrong-research",
            "payload": {"case_id": "case-a", "rows": rows},
        })).raise_for_status()
        offered = (await client.post(f"/runs/{run_id}/delegate", headers=planner,
                                     json={"role": "review"})).raise_for_status().json()
        reviewer = actors[Role.REVIEW]
        stage = await accept(client, reviewer, offered)
        path = f"/stages/{stage['id']}"
        inputs = (await client.get(path + "/input", headers=reviewer)).raise_for_status().json()
        progress = []

        class Bridge:
            stopping = Event()

            def stage_input(self, stage_id):
                return inputs

            def stage_current(self, value):
                return True

            def heartbeat(self):
                pass

            def progress(self, stage_id, step, mode, **detail):
                progress.append({"step": step, "mode": mode, **detail})

        review_artifact = await asyncio.to_thread(review, Bridge(), stage)
        for observation in progress:
            (await client.post(path + "/progress", headers=reviewer, json=observation)).raise_for_status()
        persisted = (await client.get(path + "/input", headers=reviewer)).raise_for_status().json()
        assert persisted["draft"] == review_artifact
        (await client.post(path + "/submit", headers=reviewer, json={
            "version": stage["version"], "idempotency_key": "review", "payload": review_artifact,
        })).raise_for_status()
        result = await read(client, operator, run_id)
        observations = (await client.get("/events", headers=operator)).raise_for_status().json()
        recorded = next(item for item in observations if item["target_id"] == stage["id"]
                        and item["detail"].get("code") == "STEP_EXECUTED")
        return {"verdict": review_artifact["verdict"], "status": result["status"],
                "published": result["report"] is not None, "event_id": recorded["id"],
                "mode": recorded["detail"]["mode"], "model": recorded["detail"].get("model"),
                "validations": {check["reason"] for record in result["validations"]
                                for check in record["checks"] if not check["passed"]}}


def test_model_approval_cannot_publish_over_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = Ollama(DEFAULT_URL, "qwen3:4b", 2, transport=httpx.MockTransport(
        lambda _: response({"verdict": "accept", "failures": []})))
    monkeypatch.setattr("agents.reviewer.configured_ollama", lambda: adapter)
    result = asyncio.run(bad_research_workflow(tmp_path))
    assert result["verdict"] == "accept" and result["mode"] == "llm"
    assert result["status"] == "failed" and not result["published"]
    assert {"WRONG_VALUE", "WRONG_VERDICT", "CHECKS_MISMATCH"} <= result["validations"]
