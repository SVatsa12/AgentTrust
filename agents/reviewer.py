from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from sdk.agent import run_role
from sdk.client import AgentClient
from agents.ollama import configured_ollama, infer_stage
from server.app.schemas import Id


REVIEW_FIELDS = {
    "case_id": "WRONG_CASE", "duplicates": "DUPLICATE_COMPANY", "known": "UNKNOWN_COMPANY",
    "ranking": "WRONG_RANKING", "presence": "MISSING_COMPANY", "capacity_mw": "WRONG_VALUE",
    "energy_mwh": "WRONG_VALUE", "hours": "WRONG_VALUE", "source_id": "SOURCE_MISMATCH",
    "capacity_factor_pct": "WRONG_VALUE",
}


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_id: Id
    field: Id


class Assessment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: Literal["accept", "reject"]
    failures: list[Finding] = Field(max_length=34)


def calculation_evidence(sources: list[dict]) -> tuple[dict[str, Decimal], list[str]]:
    factors = {
        source["company_id"]: (Decimal(source["energy_mwh"] * 100) / (source["hours"] * source["capacity_mw"]))
        .quantize(Decimal(".01"), ROUND_HALF_UP) for source in sources
    }
    return factors, sorted(factors, key=lambda company: (-factors[company], company))


def evaluate(inputs: dict) -> dict:
    research = inputs["research"]
    artifact = research["payload"]
    received = [row["company_id"] for row in artifact["rows"]]
    source_map = {source["company_id"]: source for source in inputs["sources"]}
    factors, ranking = calculation_evidence(inputs["sources"])
    checks = []

    def record(company: str, field: str, outcome: bool, failure: str) -> None:
        checks.append({"company_id": company, "field": field, "passed": outcome,
                       "reason": "OK" if outcome else failure})

    record("_", "case_id", artifact["case_id"] == inputs["case_id"], "WRONG_CASE")
    record("_", "duplicates", len(received) == len(set(received)), "DUPLICATE_COMPANY")
    record("_", "known", all(company in source_map for company in received), "UNKNOWN_COMPANY")
    record("_", "ranking", received == ranking, "WRONG_RANKING")
    for company, source in source_map.items():
        row = next((row for row in artifact["rows"] if row["company_id"] == company), None)
        record(company, "presence", row is not None, "MISSING_COMPANY")
        if row is None:
            continue
        for field in ("capacity_mw", "energy_mwh", "hours"):
            record(company, field, source[field] == row[field], "WRONG_VALUE")
        record(company, "source_id", source["source_id"] == row["source_id"], "SOURCE_MISMATCH")
        record(company, "capacity_factor_pct", f"{factors[company]:.2f}" == row["capacity_factor_pct"],
               "WRONG_VALUE")
    return {"research_artifact_id": research["id"], "artifact_sha256": research["sha256"],
            "verdict": "accept" if all(item["passed"] for item in checks) else "reject", "checks": checks}


def review(client: AgentClient, stage: dict) -> dict:
    inputs = client.stage_input(stage["id"])
    if "draft" in inputs:
        return inputs["draft"]
    if inputs.get("execution_recorded"):
        return evaluate(inputs)
    if not (ollama := configured_ollama()):
        verdict = evaluate(inputs)
        client.progress(stage["id"], "verification", "deterministic")
        return verdict

    research = inputs["research"]
    focus = inputs.get("plan", {}).get("focus_company_id")
    sources = sorted(inputs["sources"], key=lambda source: source["company_id"] != focus)
    factors, ranking = calculation_evidence(sources)
    present = {row["company_id"] for row in research["payload"]["rows"]}
    keys = [("_", field) for field in ("case_id", "duplicates", "known", "ranking")]
    for source in sources:
        company = source["company_id"]
        keys.append((company, "presence"))
        if company in present:
            keys.extend((company, field) for field in ("capacity_mw", "energy_mwh", "hours", "source_id", "capacity_factor_pct"))

    def allowed(value: Assessment) -> bool:
        flags = [(item.company_id, item.field) for item in value.failures]
        return len(flags) == len(set(flags)) and set(flags) <= set(keys)

    verdict, evidence = infer_stage(
        client, stage, ollama, "verification", Assessment,
        "Independently review the submitted artifact against the original sources and calculator evidence. "
        "Inspect the priority company first, then check every company and all fields. "
        "Compare each submitted numerical value, percentage and exact source ID. Check presence, unknown IDs, "
        "duplicates, case ID and ranking. For global failures use company_id _. List only failing checks using "
        "the allowed company/field pairs. Return accept with an empty failures list if all checks pass.",
        {"case_id": inputs["case_id"], "priority_company": focus, "sources": sources,
         "artifact": research["payload"], "calculator": {"factors": {key: str(value) for key, value in factors.items()},
                                                            "ranking": ranking}, "allowed_checks": keys},
        allowed,
    )
    if verdict is None:
        draft = evaluate(inputs)
    else:
        failed = {(item.company_id, item.field) for item in verdict.failures}
        draft = {"research_artifact_id": research["id"], "artifact_sha256": research["sha256"], "verdict": verdict.verdict,
                 "checks": [{"company_id": company, "field": field, "passed": (company, field) not in failed,
                             "reason": REVIEW_FIELDS[field] if (company, field) in failed else "OK"}
                            for company, field in keys]}
    client.progress(stage["id"], "verification", "llm" if verdict else "deterministic", draft=draft, **evidence)
    return draft


if __name__ == "__main__":
    run_role("Reviewer", review)
