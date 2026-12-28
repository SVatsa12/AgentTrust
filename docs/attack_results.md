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
| `attacks.fake_reviews` | PASS, 1 test. Anonymous request returned 401. Self, same-owner and nonparticipant ratings returned 403. Unfinished work returned 409. In the legitimate feedback control, eligible and duplicate ratings returned 201 and 409. Exactly one legitimate rating was stored and the recipient stayed at 50. Peer ratings carry zero verified reputation weight. |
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

The latest isolated rerun reproduced cancellation-first event #24 with workflow status **cancelled**, workflow epoch **0**, and HTTP **409** for the subsequent final submission. A separate emergency-stop fixture recorded stop event #9 and workflow cancellation event #8. The workflow was in epoch **0** when stop advanced the network to epoch **1**. These IDs belong to their fixture databases. The late-submission result is the observed HTTP response associated with the cancellation scenario.

## Autonomous recovery verification

The three original defensive runners remain independently reproducible. The separate recovery runner launches six real worker processes on loopback with temporary SQLite state and independently generated identities. It exercises process exits, timeouts, independently rejected research and reviews, bounded exhaustion, operator controls and an authenticated late result for an old assignment.

```powershell
& .\.venv\Scripts\python.exe -m attacks.recovery
& .\.venv\Scripts\python.exe -m attacks.recovery --mode ollama --scenario research_exit --scenario review_exit --scenario incorrect_research --scenario stop
```

The recovery panel shows recorded runner evidence separate from the active network's events. See the [observed workflow IDs, discovery snapshots, and timings](p1_recovery_results.json) and [P1 verification report](P1.md).

Bad-work Scenario A recorded correct Reviewer rejection, with Researcher **50 → 40** and Reviewer **50 → 55**. Scenario B recorded incorrect Reviewer approval, with Researcher **50 → 40** and Reviewer **50 → 40**. Both received HTTP 201 at artifact intake and ended with publication blocked. Each scenario used its own isolated baseline.

## Reproduce

From the project directory with the dependencies installed, run:

```powershell
.\.venv\Scripts\python -m pytest -q tests/test_identity.py tests/test_reviews.py tests/test_workflow.py tests/test_controls.py
```

Identity, rating and control API tests use in-process ASGI transport with real SQLite transactions. The successful workflow test also starts the existing launcher, a loopback HTTP server and three independent agent processes with an isolated runtime. No test requires the developer database or a model endpoint. The machine-readable summary is in [defense_evidence.json](defense_evidence.json).
