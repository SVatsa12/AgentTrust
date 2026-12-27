import json

import httpx
import pytest

from agents.brains import LLMBrain
from server.app.validator import load_cases


def reply(value: dict) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(value)}}]})


@pytest.mark.parametrize("timeout", [False, True])
def test_model_fallback(timeout: bool) -> None:
    requests = []

    def transport(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if timeout:
            raise httpx.ReadTimeout("test timeout", request=request)
        return reply({"command": "unsupported", "case_id": "case-b"})

    brain = LLMBrain("http://127.0.0.1:9876/chat", "test", transport=httpx.MockTransport(transport))
    plan, mode = brain.plan("case-a", "verified_capacity_factor")
    assert mode == "deterministic" and plan.case_id == "case-a"
    assert len(requests) == (1 if timeout else 2)


def test_structured_model_plan_and_extraction() -> None:
    _, cases = load_cases()
    sources = [row.model_dump() for row in cases["case-a"]]
    fields = ("capacity_mw", "energy_mwh", "hours")
    responses = iter([
        reply({"case_id": "case-b", "objective": "verified_capacity_factor",
               "capabilities": ["research", "fact_check"], "stages": ["research", "review"]}),
        reply({"case_id": "case-a", "objective": "verified_capacity_factor",
               "capabilities": ["research", "fact_check"], "stages": ["research", "review"]}),
        reply({"facts": [{key: row[key] for key in fields} for row in sources]}),
    ])
    brain = LLMBrain("http://127.0.0.1:9876/chat", "test",
                     transport=httpx.MockTransport(lambda request: next(responses)))
    assert brain.plan("case-a", "verified_capacity_factor")[1] == "llm"
    values, mode = brain.extract(sources)
    assert mode == "llm" and values[0].energy_mwh == 108000


def test_model_endpoint_is_loopback_only() -> None:
    with pytest.raises(ValueError):
        LLMBrain("https://example.com/chat", "test")
