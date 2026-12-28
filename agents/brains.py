import json
import logging
import os
import re
from time import monotonic
from collections.abc import Callable
from typing import Literal, Protocol, TypeVar
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

Mode = Literal["deterministic", "llm"]
Output = TypeVar("Output", bound=BaseModel)
logger = logging.getLogger(__name__)


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    case_id: str
    objective: Literal["verified_capacity_factor"]
    capabilities: tuple[Literal["research"], Literal["fact_check"]]
    stages: tuple[Literal["research"], Literal["review"]]


class Facts(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    energy_mwh: int = Field(ge=0)
    hours: int = Field(gt=0)
    capacity_mw: int = Field(gt=0)


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    facts: list[Facts] = Field(min_length=5, max_length=5)


class Brain(Protocol):
    def plan(self, case_id: str, objective: str) -> tuple[Plan, Mode]: ...
    def extract(self, sources: list[dict]) -> tuple[list[Facts], Mode]: ...


class DeterministicBrain:
    def plan(self, case_id: str, objective: str) -> tuple[Plan, Mode]:
        return Plan(case_id=case_id, objective=objective, capabilities=("research", "fact_check"),
                    stages=("research", "review")), "deterministic"

    def extract(self, sources: list[dict]) -> tuple[list[Facts], Mode]:
        facts = []
        for source in sources:
            match = re.search(r"reported (\d+) MWh generated over (\d+) hours with (\d+) MW installed\.",
                              source["source_text"])
            if match is None:
                raise ValueError("Source does not match the synthetic document format")
            energy, hours, capacity = map(int, match.groups())
            facts.append(Facts(energy_mwh=energy, hours=hours, capacity_mw=capacity))
        return facts, "deterministic"


class LLMBrain:
    def __init__(self, endpoint: str, model: str, token: str = "", timeout: float = 1.5,
                 transport: httpx.BaseTransport | None = None) -> None:
        url = urlsplit(endpoint)
        if (url.scheme not in {"http", "https"} or url.hostname not in {"127.0.0.1", "::1"}
                or url.username or url.password or url.query or url.fragment):
            raise ValueError("LLM endpoint must be an explicit loopback URL")
        if not model or not 0 < timeout <= 2:
            raise ValueError("Set a model and a timeout between zero and two seconds")
        self.endpoint, self.model, self.token, self.timeout = endpoint, model, token, timeout
        self.transport = transport
        self.fallback = DeterministicBrain()

    def structured(self, schema: type[Output], instruction: str, data: object,
                   admissible: Callable[[Output], bool]) -> Output | None:
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        with httpx.Client(timeout=self.timeout, trust_env=False, transport=self.transport) as client:
            for _ in range(2):
                try:
                    deadline = monotonic() + self.timeout
                    with client.stream("POST", self.endpoint, headers=headers, json={
                        "model": self.model, "temperature": 0, "max_tokens": 512,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": instruction + "\nReturn JSON according to this schema: "
                             + json.dumps(schema.model_json_schema())},
                            {"role": "user", "content": json.dumps(data)},
                        ],
                    }) as response:
                        response.raise_for_status()
                        raw = bytearray()
                        for chunk in response.iter_bytes():
                            if monotonic() > deadline:
                                raise httpx.ReadTimeout("Local model deadline exceeded")
                            raw.extend(chunk)
                            if len(raw) > 32768:
                                raise ValueError("Model response too large")
                    content = json.loads(raw)["choices"][0]["message"]["content"]
                    value = schema.model_validate_json(content)
                    if admissible(value):
                        return value
                except httpx.HTTPError:
                    logger.warning("Legacy model request failed. Using deterministic fallback.")
                    break
                except (ValidationError, ValueError, TypeError, KeyError, IndexError):
                    continue
            else:
                logger.warning("Legacy model output failed validation. Using deterministic fallback.")
        return None

    def plan(self, case_id: str, objective: str) -> tuple[Plan, Mode]:
        fallback, mode = self.fallback.plan(case_id, objective)
        parsed = self.structured(Plan, "Interpret the synthetic energy analysis instruction.",
                                 f"Rank the renewable energy companies by verified capacity factor for {case_id}.",
                                 lambda plan: plan == fallback)
        return (parsed, "llm") if parsed else (fallback, mode)

    def extract(self, sources: list[dict]) -> tuple[list[Facts], Mode]:
        expected = [Facts.model_validate({key: source[key] for key in Facts.model_fields}) for source in sources]
        parsed = self.structured(Extraction, "Extract facts for each synthetic document in the supplied order.",
                                 [source["source_text"] for source in sources],
                                 lambda value: value.facts == expected)
        return (parsed.facts, "llm") if parsed else self.fallback.extract(sources)


def configured_brain() -> Brain:
    if os.getenv("LLM_MODE") == "deterministic":
        return DeterministicBrain()
    endpoint, model = os.getenv("LLM_ENDPOINT"), os.getenv("LLM_MODEL")
    if endpoint and model:
        try:
            return LLMBrain(endpoint, model, os.getenv("LLM_TOKEN", ""))
        except ValueError:
            logger.warning("Invalid local model configuration; using deterministic mode")
    elif endpoint or model:
        logger.warning("Incomplete legacy model configuration; using deterministic mode")
    return DeterministicBrain()
