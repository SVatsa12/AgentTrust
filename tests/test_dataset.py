import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

data = Path(__file__).resolve().parents[1] / "datasets"
cases = json.loads((data / "renewables.json").read_text())["cases"]
expected = json.loads((data / "ground_truth.json").read_text())


def test_independent_quarters() -> None:
    assert cases.keys() == expected.keys() == {"case-a", "case-b", "case-c", "case-d"}
    rankings = {tuple(row["company_id"] for row in results) for results in expected.values()}
    assert len(rankings) == len(cases)
    rows = [row for sources in cases.values() for row in sources]
    assert len({row["source_id"] for row in rows}) == len(rows)
    assert len({row["source_text"] for row in rows}) == len(rows)
    numerical_inputs = {
        tuple((row["capacity_mw"], row["energy_mwh"], row["hours"])
              for row in sorted(sources, key=lambda item: item["company_id"]))
        for sources in cases.values()
    }
    assert len(numerical_inputs) == len(cases)


@pytest.mark.parametrize("case_id", cases)
def test_quarter(case_id: str) -> None:
    rows = cases[case_id]
    assert len(rows) == len({r["company_id"] for r in rows}) == 5
    assert len({r["source_id"] for r in rows}) == 5
    results = []
    for row in rows:
        assert row["case_id"] == case_id and row["name"] and row["source_id"]
        mw, hours, energy = row["capacity_mw"], row["hours"], row["energy_mwh"]
        assert mw > 0 and hours > 0 and 0 <= energy <= mw * hours
        for fact in (row["name"], f"{mw} MW", f"{hours} hours", f"{energy} MWh"):
            assert fact in row["source_text"]
        ratio = Decimal(100) * energy / (mw * hours)
        results.append((row["company_id"], ratio.quantize(Decimal(".01"), ROUND_HALF_UP)))
    results.sort(key=lambda pair: (-pair[1], pair[0]))
    assert expected[case_id] == [
        dict(rank=i, company_id=company, capacity_factor_pct=str(value))
        for i, (company, value) in enumerate(results, 1)
    ]
