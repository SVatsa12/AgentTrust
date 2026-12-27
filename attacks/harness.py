"""Run only allowlisted, existing pytest checks against temporary ASGI fixtures."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = {
    "impersonation": "tests/test_identity.py::test_identity_lifecycle",
    "fake_reviews": "tests/test_reviews.py::test_rating_relationship_and_zero_reputation_effect",
    "bad_work": "tests/test_workflow.py::test_invalid_research_cannot_publish",
}


def run(scenario: str) -> int:
    title = scenario.replace("_", " ").title()
    print(f"\n{title} | defensive regression | in-process HTTPX ASGITransport + temporary SQLite", flush=True)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-s", TESTS[scenario]], cwd=ROOT, check=False,
    )
    print(f"{title}: {'PASS' if result.returncode == 0 else 'FAIL'}", flush=True)
    return result.returncode
