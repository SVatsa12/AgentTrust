import hashlib
import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from .schemas import Check, Contract, Research, Review, Summary

DATASET = Path(__file__).resolve().parents[2] / "datasets" / "renewables.json"
FACTS = ("capacity_mw", "energy_mwh", "hours")


class Source(Contract):
    company_id: str
    case_id: str
    name: str
    capacity_mw: int
    energy_mwh: int
    hours: int
    source_id: str
    source_text: str


def load_cases() -> tuple[str, dict[str, tuple[Source, ...]]]:
    data = json.loads(DATASET.read_text(encoding="utf-8"))
    cases = {}
    for case_id, raw in data["cases"].items():
        rows = tuple(Source.model_validate(row, strict=True) for row in raw)
        if (len(rows) != 5 or len({x.company_id for x in rows}) != 5
                or len({x.source_id for x in rows}) != 5
                or any(x.case_id != case_id or x.capacity_mw <= 0 or x.hours <= 0
                       or not 0 <= x.energy_mwh <= x.capacity_mw * x.hours
                       or not all(value in x.source_text for value in (
                           x.name, f"{x.capacity_mw} MW", f"{x.energy_mwh} MWh", f"{x.hours} hours"))
                       for x in rows)):
            raise ValueError("Invalid canonical dataset")
        cases[case_id] = rows
    return data["version"], cases


def digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def check(company: str, field: str, passed: bool, reason: str) -> Check:
    return Check(company_id=company, field=field, passed=passed, reason="OK" if passed else reason)


def validate_research(case: tuple[Source, ...], artifact: Research) -> list[Check]:
    expected = {source.company_id: source for source in case}
    ids = [row.company_id for row in artifact.rows]
    values = {x.company_id: (Decimal(100) * x.energy_mwh / (x.capacity_mw * x.hours))
              .quantize(Decimal(".01"), rounding=ROUND_HALF_UP) for x in case}
    order = sorted(values, key=lambda key: (-values[key], key))
    checks = [check("_", "case_id", artifact.case_id == case[0].case_id, "WRONG_CASE"),
              check("_", "duplicates", len(ids) == len(set(ids)), "DUPLICATE_COMPANY"),
              check("_", "known", set(ids) <= expected.keys(), "UNKNOWN_COMPANY"),
              check("_", "ranking", ids == order, "WRONG_RANKING")]
    for company, source in expected.items():
        row = next((item for item in artifact.rows if item.company_id == company), None)
        checks.append(check(company, "presence", row is not None, "MISSING_COMPANY"))
        if row is None:
            continue
        checks.extend(check(company, field, getattr(row, field) == getattr(source, field), "WRONG_VALUE")
                      for field in FACTS)
        checks.append(check(company, "source_id", row.source_id == source.source_id, "SOURCE_MISMATCH"))
        checks.append(check(company, "capacity_factor_pct", row.capacity_factor_pct == str(values[company]),
                            "WRONG_VALUE"))
    return checks


def validate_review(case: tuple[Source, ...], research_artifact: Research, review_artifact: Review,
                    *, artifact_id: str, artifact_digest: str) -> list[Check]:
    expected = validate_research(case, research_artifact)
    actual = {(item.company_id, item.field): (item.passed, item.reason) for item in review_artifact.checks}
    required = {(item.company_id, item.field): (item.passed, item.reason) for item in expected}
    return [
        check("_", "reference", review_artifact.research_artifact_id == artifact_id
              and review_artifact.artifact_sha256 == artifact_digest
              and digest(research_artifact.model_dump()) == artifact_digest, "ARTIFACT_MISMATCH"),
        check("_", "verdict", (review_artifact.verdict == "accept") == all(x.passed for x in expected),
              "WRONG_VERDICT"),
        check("_", "coverage", actual == required and len(actual) == len(review_artifact.checks),
              "CHECKS_MISMATCH"),
    ]


def validate_final(case: tuple[Source, ...], verified_artifact: Research, final_summary: Summary,
                   *, research_id: str, review_id: str) -> list[Check]:
    top = verified_artifact.rows[0]
    return [
        check("_", "references", final_summary.research_artifact_id == research_id
              and final_summary.review_artifact_id == review_id, "ARTIFACT_MISMATCH"),
        check("_", "canonical", all(x.passed for x in validate_research(case, verified_artifact)), "INVALID_RESEARCH"),
        check("_", "summary", final_summary.top_company_id == top.company_id
              and final_summary.capacity_factor_pct == top.capacity_factor_pct, "WRONG_VALUE"),
    ]
