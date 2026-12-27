from decimal import ROUND_HALF_UP, Decimal

from sdk.agent import run_role
from sdk.client import AgentClient


def evaluate(inputs: dict) -> dict:
    research = inputs["research"]
    artifact = research["payload"]
    received = [row["company_id"] for row in artifact["rows"]]
    source_map = {source["company_id"]: source for source in inputs["sources"]}
    factors = {}
    for company, source in source_map.items():
        possible = Decimal(source["hours"]) * source["capacity_mw"]
        factors[company] = (Decimal(source["energy_mwh"] * 100) / possible).quantize(
            Decimal(".01"), ROUND_HALF_UP)
    ranking = sorted(source_map)
    ranking.sort(key=factors.__getitem__, reverse=True)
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
    verdict = evaluate(client.stage_input(stage["id"]))
    client.progress(stage["id"], "verification", "deterministic")
    return verdict


if __name__ == "__main__":
    run_role("Reviewer", review)
