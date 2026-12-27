# Defensive verification results

## Independent verification commands

Run these from `agenttrust/` in PowerShell with the project virtual environment installed:

```powershell
& .\.venv\Scripts\python.exe -m attacks.impersonation
& .\.venv\Scripts\python.exe -m attacks.fake_reviews
& .\.venv\Scripts\python.exe -m attacks.bad_work
& .\.venv\Scripts\python.exe -m attacks.run_all
```

All four commands exited successfully. They run selected pytest fixtures through HTTPX ASGITransport against the FastAPI app in process. Each test uses a fresh temporary SQLite database. No server URL or live deployment is involved.

| Command | Observed result |
|---|---|
| `attacks.impersonation` | PASS, 1 test. Wrong key and replay each returned HTTP 401 for all three fixture identities. Concurrent verification returned 200 and 401. Trust stayed 50 and history stayed empty. Anonymous denials remained unattributed. |
| `attacks.fake_reviews` | PASS, 1 test. Anonymous request returned 401. Self, same-owner and nonparticipant ratings returned 403. Unfinished work returned 409. Concurrent eligible and duplicate ratings returned 201 and 409. One rating was stored and target trust stayed 50. |
| `attacks.bad_work` | PASS, 2 tests. Concurrent submissions returned 201 and 409. Research was rejected and neither workflow published a report. Researcher trust went from 50 to 40 once in each test. A later duplicate returned 409. Reviewer trust reached 55 for correct rejection and 40 for incorrect approval. Discovery selected the alternative at trust 50. |
| `attacks.run_all` | PASS, 3 of 3 scenarios and 4 pytest cases. Each scenario ran in its own pytest process. |

## Earlier control and integration evidence

The full test run on Windows with Python 3.12.6 passed 45 tests in 10.01 seconds. The observations below come from isolated test databases. They document defensive assertions. Standalone adversarial clients and their external HTTP evidence were outside this verification.

The dashboard shows archived observations in **Attack Arena → Recorded Security Verification**, above the separate live audit feed.

| Defense | Expected | Observed |
|---|---|---|
| Identity binding | A signature from a different enrolled key cannot authenticate the claimed identity | Wrong-key and altered proof requests returned 401. Concurrent verification produced one 200 and one 401. Replay returned 401 and anonymous denials remained unattributed. |
| Work authorization | Another authenticated agent cannot accept the Planner's stage | The acceptance request returned 403. Agent and anonymous requests to operator controls returned 401. |
| Social feedback | Only eligible participants can rate, and ratings leave verified trust unchanged | Self, same-owner and nonparticipant requests returned 403. Unfinished work returned 409. Concurrent identical eligible requests produced one 201 and one 409. Exactly one rating was stored and the recipient stayed at 50 in the isolated ratings test. |
| Reward deduplication | A completed repeated case cannot award the same owner and role twice | Live Case A raised all three scores from 50 to 55. Repeated Case A produced three reward-deduplication events with scores unchanged. Case B moved all three to 60. |
| Invalid work | Independent validation prevents publication even if a Reviewer incorrectly approves it | The submitting Researcher fell from 50 to 40 once. The operator could inspect the rejected artifact. No report was published, and the next discovery selected the eligible 50-point alternative. Correct rejection took the Reviewer from 50 to 55. Incorrect approval took the Reviewer from 50 to 40. |
| Persistence and cancellation | Stopped state survives restart, and cancelled work stays cancelled | The stopped state and incremented epoch survived reopening the database. Resume allowed a fresh run at epoch 1. The prior run at epoch 0 stayed cancelled and late progress and delegation returned 409. |

## Commit ordering

The isolated databases each have their own event IDs. The first two observations force opposite commit orders. The third lets the requests race.

| Test | Submit HTTP | Cancel HTTP | Final state | Planner score | Stored artifacts | Operator event |
|---|---:|---:|---|---:|---:|---|
| Cancellation first | 409 | 200 | cancelled | 50 | 2 | 24 `OPERATOR_RUN_CANCELLED` |
| Completion first | 201 | 409 | completed | 55 | 3 | 26 `RUN_ALREADY_TERMINAL` |
| Concurrent requests | 201 | 409 | completed | 55 | 3 | 26 `RUN_ALREADY_TERMINAL` |

Already validated research and review were preserved at 55 in each case. The concurrent outcome describes the observed run. Either valid commit order is acceptable.

## Reproduce

From the project directory with the dependencies installed, run:

```powershell
.\.venv\Scripts\python -m pytest -q tests/test_identity.py tests/test_reviews.py tests/test_workflow.py tests/test_controls.py
```

Identity, rating and control API tests use in-process ASGI transport with real SQLite transactions. The successful workflow test also starts the existing launcher, a loopback HTTP server and three independent agent processes with an isolated runtime. No test requires the developer database or a model endpoint. The machine-readable summary is in [defense_evidence.json](defense_evidence.json).
