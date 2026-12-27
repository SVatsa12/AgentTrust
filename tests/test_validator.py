from copy import deepcopy
from typing import Any

import pytest

from agents.reviewer import evaluate
from server.app.schemas import Research, Review, Summary
from server.app.validator import digest, load_cases, validate_final, validate_research, validate_review


@pytest.fixture
def fixture() -> tuple:
    _, cases = load_cases()
    case = cases["case-a"]
    payload = {"case_id": "case-a", "rows": [
        {"company_id": row.company_id, "capacity_mw": row.capacity_mw, "energy_mwh": row.energy_mwh,
         "hours": row.hours, "source_id": row.source_id, "capacity_factor_pct": pct}
        for row, pct in zip(case, ("50.00", "45.00", "40.00", "35.00", "30.00"))
    ]}
    return case, payload


@pytest.mark.parametrize(("change", "code"), [
    ("factor", "WRONG_VALUE"), ("generation", "WRONG_VALUE"), ("source", "SOURCE_MISMATCH"),
    ("duplicate", "DUPLICATE_COMPANY"), ("duplicate", "MISSING_COMPANY"),
    ("unknown", "UNKNOWN_COMPANY"), ("order", "WRONG_RANKING"), ("case", "WRONG_CASE"),
])
def test_reject_research(fixture: tuple, change: str, code: str) -> None:
    case, original = fixture
    payload = deepcopy(original)
    rows = payload["rows"]
    if change == "factor":
        rows[0]["capacity_factor_pct"] = "49.00"
    elif change == "generation":
        rows[0]["energy_mwh"] -= 1
    elif change == "source":
        rows[0]["source_id"] = rows[1]["source_id"]
    elif change == "duplicate":
        rows[0] = rows[1]
    elif change == "unknown":
        rows[0]["company_id"] = "unknown"
    elif change == "order":
        rows[0], rows[1] = rows[1], rows[0]
    else:
        payload["case_id"] = "case-b"
    result = validate_research(case, Research.model_validate(payload))
    assert code in {check.reason for check in result if not check.passed}


@pytest.mark.parametrize("wrong_work", [False, True])
def test_independent_review(fixture: tuple, wrong_work: bool) -> None:
    case, payload = fixture
    if wrong_work:
        payload["rows"][2]["source_id"] = payload["rows"][1]["source_id"]
    sha256 = digest(payload)
    report: dict[str, Any] = evaluate({"case_id": "case-a", "sources": [x.model_dump() for x in case],
                                      "research": {"id": "artifact", "sha256": sha256, "payload": payload}})
    research = Research.model_validate(payload)
    assert report["verdict"] == ("reject" if wrong_work else "accept")
    assert all(x.passed for x in validate_review(case, research, Review.model_validate(report),
                                                 artifact_id="artifact", artifact_digest=sha256))
    report["verdict"] = "accept" if wrong_work else "reject"
    checks = validate_review(case, research, Review.model_validate(report),
                             artifact_id="artifact", artifact_digest=sha256)
    assert any(x.reason == "WRONG_VERDICT" for x in checks)
    summary = Summary(research_artifact_id="artifact", review_artifact_id="review", top_company_id="aurora",
                      capacity_factor_pct="50.00")
    final = validate_final(case, research, summary, research_id="artifact", review_id="review")
    assert all(x.passed for x in final) != wrong_work
