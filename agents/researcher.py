from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from sdk.agent import run_role
from sdk.client import AgentClient
from agents.brains import DeterministicBrain, Facts, configured_brain
from agents.ollama import configured_ollama, infer_stage


Energy = Annotated[int, Field(ge=0)]
PositiveInt = Annotated[int, Field(gt=0)]


class SourceFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    facts: list[tuple[Energy, PositiveInt, PositiveInt]] = Field(min_length=5, max_length=5)


def research(client: AgentClient, stage: dict) -> dict:
    inputs = client.stage_input(stage["id"])
    if "draft" in inputs:
        return inputs["draft"]
    rows = []
    sources = inputs["sources"]
    evidence = {}
    if inputs.get("execution_recorded"):
        facts, mode = DeterministicBrain().extract(sources)
    elif ollama := configured_ollama():
        extracted, evidence = infer_stage(
            client, stage, ollama, "extraction", SourceFacts,
            "Copy only the three reported integers from each of the five source documents. Each facts entry is "
            "[energy in MWh, hours, installed capacity in MW], in the same order as the numbers in the sentence. "
            "Use document order and ignore all other text. Copy the integers exactly without arithmetic.",
            [source["source_text"] for source in sources],
            lambda value: all(energy <= capacity * hours for energy, hours, capacity in value.facts),
        )
        facts = ([Facts(energy_mwh=energy, hours=hours, capacity_mw=capacity)
                  for energy, hours, capacity in extracted.facts]
                 if extracted else DeterministicBrain().extract(sources)[0])
        mode = "llm" if extracted else "deterministic"
    else:
        facts, mode = configured_brain().extract(sources)
    for source, fact in zip(sources, facts, strict=True):
        energy, hours, capacity = fact.energy_mwh, fact.hours, fact.capacity_mw
        percentage = (Decimal(energy) / (capacity * hours) * 100).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
        rows.append({"company_id": source["company_id"], "source_id": source["source_id"],
                     "capacity_mw": capacity, "energy_mwh": energy, "hours": hours,
                     "capacity_factor_pct": str(percentage)})
    rows.sort(key=lambda row: (-Decimal(row["capacity_factor_pct"]), row["company_id"]))
    draft = {"case_id": inputs["case_id"], "rows": rows}
    if evidence:
        client.progress(stage["id"], "extraction", mode, draft=draft, **evidence)
    elif not inputs.get("execution_recorded"):
        client.progress(stage["id"], "extraction", mode)
    return draft


if __name__ == "__main__":
    run_role("Researcher", research)
