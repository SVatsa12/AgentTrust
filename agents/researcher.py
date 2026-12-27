from decimal import ROUND_HALF_UP, Decimal

from sdk.agent import run_role
from sdk.client import AgentClient
from agents.brains import configured_brain


def research(client: AgentClient, stage: dict) -> dict:
    inputs = client.stage_input(stage["id"])
    rows = []
    facts, mode = configured_brain().extract(inputs["sources"])
    client.progress(stage["id"], "extraction", mode)
    for source, fact in zip(inputs["sources"], facts, strict=True):
        energy, hours, capacity = fact.energy_mwh, fact.hours, fact.capacity_mw
        percentage = (Decimal(energy) / (capacity * hours) * 100).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP)
        rows.append({"company_id": source["company_id"], "source_id": source["source_id"],
                     "capacity_mw": capacity, "energy_mwh": energy, "hours": hours,
                     "capacity_factor_pct": str(percentage)})
    rows.sort(key=lambda row: (-Decimal(row["capacity_factor_pct"]), row["company_id"]))
    return {"case_id": inputs["case_id"], "rows": rows}


if __name__ == "__main__":
    run_role("Researcher", research)
