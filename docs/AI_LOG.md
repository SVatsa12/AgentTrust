# AgentTrust AI work log
## 27 December 2026 · 20:32 IST onward · Codex (GPT-6)

- Read the AgentTrust v4 plan from Downloads because the workspace lacked a root plan. Copied it into the new Git repository and verified identical file hashes.
- Built Phase 1A settings, SQLAlchemy schema and sessions, Pydantic contracts, FastAPI health service, synthetic quarterly data, tests and setup documentation. Kept later services out of scope.
- Corrected empty string type annotations caught on import. Verified in-memory table creation. Used direct HTTPX ASGI requests after a TestClient deprecation warning.
- Windows sandbox restrictions affected pip, temporary directories and SQLite. Retried environment setup and verification with permissions. Initial pytest run had 4 passes and 10 setup errors. Final python -m pytest -q run on Python 3.12.6 had 14 passes, zero failures and zero errors in 1.60 seconds. Both fixture rankings matched Decimal recomputation. pip check found no broken dependencies.
- At 20:37 IST onward tested real Uvicorn startup on loopback. A forced launcher shutdown left a temporary file locked during cleanup. Rechecked with graceful server shutdown on port 18744. Health and docs returned HTTP 200 and the temporary directory cleaned up successfully.
- Linux/macOS setup and additional Python versions remain unverified. No authentication, attack or collaboration outcomes were measured.

## 27 December 2026 · Phase 1B · Codex (GPT-6.2)

- Added synthetic ownership and fixed role policies, Ed25519 enrollment and challenge verification, JWT authentication, operator and agent authorization, heartbeat and control, and persisted identity events. Reused the Phase 1A schema and added SQLite write transactions for credential consumption.
- Added the SDK, three separate agent modules and the local launcher. Operator and JWT signing credentials reach the server through stdin. Agent subprocesses receive a restricted environment and only their own enrollment ticket when needed.
- An initial live probe timed out while connecting. The application logs showed all three agents had already registered, signed in and sent heartbeats. Retried with transport error handling and fresh loopback ports. Both launches completed against one isolated runtime and showed consistent IDs, three owners, fresh heartbeats and unchanged trust scores. The children shut down and the temporary data was removed.
- Final `python -m pytest -q` on Windows with Python 3.12.6 reported 17 passed, zero failures and zero errors in 2.74 seconds. Coverage includes concurrent replay rejection, wrong-key impersonation denial, role authorization and a single SDK reauthentication retry. The Git index was empty and no tracked credentials or keys were present.

## 27 December 2026 · Phase 2A · Codex (GPT-6.2)

- The Phase 1 baseline was 17 passed in 2.22 seconds. The existing dataset tests independently checked the capacity factors and ranking of both cases before workflow changes.
- Added deterministic discovery, persistent decisions and events, transactional stage transitions, offer reassignment, and independently validated research, review and final reports. Used the existing schema and kept settlement out of this phase. The live agents use canonical source documents and structured case inputs.
- The final suite reported 32 passed in 7.39 seconds on Windows and Python 3.12.6. The loopback test used the existing launcher with a temporary database, a real FastAPI server and three separately authenticated agent processes. It checked three distinct assignees and three submission events per completed run.
- In a captured full-suite run, case A `18eab1499f964890b4950f1918ed4b28` ranked Aurora 50.00%, Boreal 45.00%, Cedar 40.00%, Delta 35.00% and Ember 30.00%. Case B `c04b0388591448758f5c832be1871610` ranked Cedar 57.97%, Boreal 43.48%, Ember 40.58%, Aurora 28.99% and Delta 17.39%. Case B's recorded root decision `d2c1a5fcd482401ea91273bd5b123205` excluded two agents for capability and permission mismatch and selected the eligible Planner.
- Concurrent research submissions returned one 201 and one 409 in the API test. Both a correct rejection and an incorrect approval of invalid research closed their runs with no published report. Deadline coverage verified reassignment, then failure once the candidate pool was exhausted, with both scores unchanged. Temporary verification data and processes were cleaned up.

## 27 December 2026 · Phase 2B · Codex (GPT-6.2)

- Verified the 32-test Phase 2A baseline in 13.58 seconds. Reused the existing settlements, reward eligibility, ratings and trust history tables. Settlement now shares the stage validation transaction. Added separate rating APIs, trust evidence in history and execution-mode events.
- The final Windows run reported 39 passed in 9.35 seconds. Three independent agents completed Case A `5d191f8ee8e743aeb6caf1d422db01ac` and each moved from 50 to 55. Repeating Case A in `3deb5681e1c146f8aa59e467ee6054ec` produced three `REWARD_ALREADY_EARNED` records with all scores still at 55. Case B `712ec41658a0467aa32248f0640254cc` increased all three scores to 60. A legitimate five-star rating after the first run left the Researcher's score at 55.
- In isolated API scenarios, registered Researchers submitted incorrect numerical work and fell from 50 to 40. The next discovery chose the eligible 50-point alternative in both runs. A correct rejection moved the Reviewer from 50 to 55. An incorrect approval moved the Reviewer from 50 to 40. Neither scenario published a report. Tested simultaneous submissions, simultaneous ratings, score clamping, owner-level reward deduplication and accepted-stage timeout.
- No local model endpoint was configured for the live workflows. Execution-mode events recorded deterministic planning, extraction and verification. Controlled HTTP responses exercised successful structured planning and extraction, unsupported suggestions, invalid output and timeout fallback. The optional adapter accepts loopback endpoints only. Reviewer checks remained deterministic.
- During review, adjusted deadline handling so a Planner still waiting on active child work is cancelled without charging the child delay to the Planner. Existing development state was preserved. Previous completed runs were not retroactively settled.

## 27 December 2026 · Phase 3A controls · Codex (GPT-6.2)

- Confirmed a 39-test baseline in 8.94 seconds. Implemented operator cancellation, suspension, restoration, persistent stop and resume, and operator-only artifact inspection. Reused the existing SQLite write transaction and cancellation settlement path.
- Added stage-scoped control polling before work and publication. A worker regression confirmed a local result was discarded after control marked the stage stale. Operator actions record a reason and event ID. Repeated stop keeps the same epoch.
- The intermediate suite passed 44 tests. The final suite passed 45 tests in 10.01 seconds, including successful real loopback workflows. Cancellation-first rejected the late submission at HTTP 409. Completion-first and the observed concurrent run preserved the legitimate result and returned HTTP 409 for cancellation. Existing research and review rewards were preserved in both orders.
- Recorded defensive test observations and structured evidence for this run. Standalone adversarial commands were not implemented or executed. Fixture databases and processes were isolated from development data.

## 27 December 2026 · Phase 3B · Codex (GPT-6.2)

- Inspected the generated OpenAPI contract and built a React, TypeScript, Vite and Tailwind dashboard with React Flow, Recharts and Lucide. Used native forms and confirmation dialogs. Added one operator-only snapshot endpoint for real workflow inventories, timestamps, assignments, availability and stored outcome counts. Reused the existing mutation and inspection APIs.
- Scoped an ambiguous browser test selector to the metric tile. The first laptop screenshot revealed a clipped graph after resize. Added responsive fitting, graph margins and a fit button. During the controls check, a restored Planner needed a fresh heartbeat. The workflow form now waits for an available Planner before enabling start.
- `npm run typecheck` and `npm run build` passed. Vite reported a large JavaScript chunk and a directive warning from the chart dependency tree. The backend suite passed 46 tests in 10.55 seconds.
- The built app passed a Chrome smoke test on Windows against an isolated FastAPI server and three independent agents. The test checked invalid and valid operator sign-in, three graph identities and two delegation edges, Case A completing with Aurora at 50.00%, a live 50 to 55 trust event, suspend and restore, Case B cancellation, emergency stop and resume, security filtering, simulated browser disconnect and recovery, and sign-out. The browser reported no uncaught page errors.
- Captured and inspected the desktop and laptop overview and verified report screenshots. Live test services shut down. The Security Center uses observed audit data and displays Not run for the standalone attack scenarios. No Phase 3C functionality was added.

## 27 December 2026 · Phase 3C integration · Codex (GPT-6.2)

- Baseline was 46 backend tests passed in 10.12 seconds. The frontend build succeeded. The checkout contained defensive test evidence and no standalone attack scripts beyond the empty package initializer.
- Added unified loopback serving for the built dashboard and API. The launcher now detects an occupied port before startup, accepts `--dashboard --copy-token`, keeps secrets out of agent child environments, and waits for real heartbeats. Startup after a preserved operator stop exposes the dashboard for resuming while readiness waits. Clipboard behavior was tested with a stub rather than changing the desktop clipboard.
- Added authorized access to archived regression observations from the Security Center. The live audit feed and archived evidence are separate. No standalone scenario was executed. Live mode remained deterministic and the bonus recovery path was omitted.
- The isolated Chrome run completed Case A `2573363831694355a4b56c74205cd2a9` with all agents at 55, cancelled Case B `bd9e7ff8ab1b49aab6b4abca4f0b2c3e`, then resumed and completed fresh Case B `02db7316ecae4848bfbee6ddebefeccf` with all agents at 60. It also exercised suspend, restore, audit filtering and disconnect recovery. Restarted on the same port with the same isolated runtime. The stopped state persisted and resume kept the same three identities, three owners and scores.
- Final verification on Windows reported 49 passed in 13.84 seconds. Frontend type checking, a clean lockfile install using the local npm cache, and the production build passed. Vite still emitted bundle-size and dependency directive warnings. Active development data was not used for integration tests. Linux and macOS launch instructions were documented without a live cross-platform test.

### Standalone runner follow-up

- Re-ran the defensive backend suite in isolation. All 49 tests passed in 11.24 seconds. The dashboard production build passed with the existing bundle-size and dependency directive warnings.
- Standalone attack clients were not implemented or executed. No new attack execution evidence was added.

### Independent defensive verification

- Added fixed pytest entry points for identity and replay, rating eligibility, and invalid research with correct rejection or incorrect approval. Existing tests now print observed response codes and score changes. No live attack tooling or network configuration was added.
- Ran the three individual commands and the combined runner on Windows. They passed 1, 1 and 2 tests respectively. The combined runner repeated all four cases across three isolated pytest processes and reported PASS for all three scenarios. HTTPX ASGITransport exercised the application in process with synthetic fixtures and temporary databases.
- The full backend regression suite passed all 49 tests in 10.84 seconds after the reporting changes.

### P0 evidence-first redesign

- Confirmed the baseline frontend build. Restructured the dashboard into Live Run, Attack Arena, and Agent Directory with warm ivory surfaces and forest-green actions. The old section hashes resolve to their corresponding new pages. Reused agent topology, report rendering, trust history, and existing operator controls.
- Live Run now reads per-artifact validation checks from the existing run response and ties them to the corresponding workflow stages. The launch area and history share the selected workflow's current status. Attack Arena uses recorded regression observations and identifies them as isolated HTTPX ASGITransport verification. The live event stream remains separate. No backend code or schema changes were needed.
- The first browser assertion counted hidden detail labels as well as visible status badges. Scoped the assertion to the visible badges. A separate rejected-work probe initially mangled the Unicode arrow when sent through PowerShell. Re-ran with an encoding-independent selector, which verified publication blocked, `WRONG_VALUE`, recorded trust 50 to 40, and no final report.
- Frontend type checking and production build passed. Vite retained its nonblocking bundle-size and dependency directive warnings. The complete backend suite passed 49 tests in 12.01 seconds. Chrome passed authentication, both live cases, discovery inspection, validated report, status consistency, all operator controls, audit filtering, and recovery after a simulated disconnection. Inspected captures at 1440 and 1180 pixels. The final Case A run was `c1c241917cd5469f89c762ade2da7e61`. Fresh Case B completed at `3ad179361d674102bfb3e27498f455cf` and left all three scores at 60. Restart retained the isolated state. Captures are in `dashboard/verification/p0/`.

### P1 evidence and operator controls

- Added operator-scoped reputation receipts for Live Run and Agent Directory. Duplicate-reward audit entries now preserve their event-time score and validation references. Older entries use preceding scored audit records and the stored stage validation when available. A regression verified that an older Case A duplicate still reads 55 to 55 after Case B has raised the live scores to 60.
- Reused persisted discovery snapshots for eligible ranks, score-at-selection and exclusion reasons. Attack Arena compares the recorded Researcher selections before and after the bad-work penalty. Added fingerprint-derived identity glyphs and an emergency-stop banner driven by the current epoch and cancellation audit record.
- The complete backend suite passed all 51 tests in 11.57 seconds. The individual ASGITransport checks passed 1 impersonation, 1 fake-review and 2 bad-work cases. The combined runner passed 3/3 scenarios. TypeScript and the Vite production build passed with the existing chunk-size and dependency directive warnings.
- Headless Chrome followed the launcher-issued link on a fresh loopback instance, refreshed the signed-in session, completed Case A and Case B, and verified three duplicate-reward receipts on a repeated Case A. It inspected historical discovery and execution mode, suspended and restored an agent, verified a workflow cancellation from emergency stop, resumed, and checked archived and live evidence at desktop and mobile widths.
- No permitted local model endpoint was configured or identified. The three agents ran deterministically and reported that mode. The optional replacement workflow was deferred to preserve the verified settlement and publication paths. No agent acknowledgment timestamps were inferred.

## 28 December 2026 · Final submission audit · Codex

- Read the official Problem 2 PDF and matched its five build requirements, three independently runnable defensive scenarios, demo and one-page report against the implementation. Froze feature changes, shortened the launcher profile dump, and removed an empty frontend placeholder.
- Final backend regression after the launcher cleanup: 51 passed in 10.76 seconds. Standalone impersonation, fake-review and bad-work commands passed 1, 1 and 2 cases. Combined runner passed all 3 scenarios. TypeScript and the Vite production build passed with the existing bundle-size and dependency-directive warnings.
- Verified the unified launcher in Chrome using an isolated runtime. It signed in, preserved the session on refresh, completed both cases, denied duplicate rewards, and exposed recorded discovery, validation and operator control evidence. The same-port restart preserved all three agent IDs, all three scores at 60 and completed workflow history.
- The initial restart harness verified persistence but failed temporary-directory cleanup on Windows because it retained a SQLite connection. Explicitly closed the inspection connection and reran the Chrome and same-port restart checks through clean shutdown.
- Reviewed candidate repository files for common credential signatures, secret-bearing filenames and matches to the three ignored local private keys, with zero findings. Confirmed environment files, private keys, SQLite data and build output are ignored. The PDF was extracted and verified as exactly one readable page.
- Final live mode was deterministic. The optional local model and self-healing path were outside the verified demo. Prepared the README, report, demo script and judging Q&A. Recording and submission remain with the developer.
- Installed the frontend in a fresh temporary directory from the repository lockfile with `npm ci` and rebuilt successfully. The same nonblocking Vite warnings appeared.

### Final evidence-consistency pass

- Agent Directory now separates validated stages, reward-eligibility entries, duplicate-reward audit events and current reputation. Discovery displays the requester from the persisted discovery audit event alongside the candidate from the saved decision. Live Run distinguishes the next case from the inspected run and gives a reason when workflow start is disabled.
- Attack Arena separates the legitimate feedback control from rejected fake reviews and shows the two isolated bad-work variants independently. Reproduced archived emergency-stop event #9, workflow cancellation event #8, and a separate cancellation-first event #24 with an observed HTTP 409 final-submission rejection. Each fixture ID is scoped to its own database.
- Final backend suite: 51 passed in 10.56 seconds. Individual impersonation, fake-review and bad-work runners passed 1, 1 and 2 cases. Combined runner passed 3/3 scenarios. TypeScript and the Vite production build passed with the existing bundle-size and dependency-directive warnings.
- The first verification attempts revealed that some audit entries omit a code and that the browser can render part of the receipt list while the run is still settling. The assertions now tolerate optional audit fields, inspect the expanded decision, and wait for all three receipts.
- The final headless Chrome run passed against a temporary runtime. It exercised both cases, discovery attribution, persisted counters, expandable fingerprint, stop and resume, and the separate recorded scenarios and human-control evidence.

### P0A local inference verification

- Audited and preserved the legacy adapter and 53-test deterministic baseline on `feature/live-llm-integration`. Native Ollama outputs now drive the Planner's stored plan, Researcher's source extraction, and Reviewer's submitted verdict. The server continues to control assignments, settlement and publication.
- The initial pilot fell back when the 4B model produced invalid Case C extraction outputs. Changed native extraction to an ordered numeric schema and reran all four cases on both installed models. Both published 4/4 and passed 12/12 artifact validations with zero final benchmark retries or fallbacks. Warm workflow medians were 8.32 seconds for 4B and 18.66 seconds for 8B. Selected 4B as the opt-in Ollama default.
- In independent real inference fixtures both models incorrectly approved the bad numerical artifact. The API rejected publication with `WRONG_VALUE`, `WRONG_VERDICT` and `CHECKS_MISMATCH`. Both models also passed cancellation and emergency-stop checks during inference.
- Backend regression passed 62 tests. All separate defensive runners and the combined runner passed. TypeScript and Vite passed with the existing build warnings. Chrome passed the deterministic smoke and native Qwen publication, then verified explicit deterministic fallback in all three roles with a refused loopback endpoint. A first fallback-browser check used an overly strict pipeline button selector; rerunning with the accessible labels confirmed the actual fallback state.
- Recorded sample sizes, timings, evidence files, commands and acceptance traceability in [P0A.md](P0A.md). Main and existing runtime state were left intact.

### P0B competitive network

- Verified that the feature branch started at P0A commit 52dd24d and ran all 62 baseline tests before editing. Reused persisted discovery, stage settlement, secure enrollment and P0A worker roles. The earlier identity test imports the basic provisioning preset, so its compatibility export is retained.
- The competitive preset starts six actual processes with separate owner records, keys, heartbeats and logs. Compatibility tests expanded a stopped basic runtime, resumed enrollment, and verified the original IDs, scores and report. All six workers completed work across the isolated test runs. Terminating one worker after readiness left the remaining workers able to publish.
- In two isolated six-identity negative fixtures, independent validation moved the rejected Researcher from 50 to 40 and future discovery selected a 50-point alternative. A correct Reviewer rejection earned 55 and kept the selection; an incorrect approval dropped to 40 and lost it to the other Reviewer at 50.
- Final backend suite passed all 72 tests. The three original defenses, TypeScript and the production build passed. The original Chrome smoke passed. A fresh competitive Chrome run inspected all six profiles and both candidate tables and published Case D with native Qwen3:4b in all three assigned roles.

### P1 recovery verification

- Verified P0B ancestry and the 72-test baseline on the existing feature branch. Reused assignment IDs, epochs, SQLite write transactions, rank snapshots and settlement. Recovery is opt-in. Suspension, cancellation and emergency stop retain operator authority.
- The first unavailable-candidate fixture revealed that readiness treated any intentionally suspended worker as an initial pause. Updated the launcher to count registered suspended workers separately and reran the isolated scenarios. The stale-result proof was then tightened to submit while the replacement workflow was still running.
- Ten deterministic competitive runs and four native Qwen3:4b runs produced actual recovery, exhaustion and control evidence. In the native run set, all three publication-eligible runs published and the emergency-stopped run stayed cancelled. A revoked identity received HTTP 409 after network resume. Shared-endpoint failure caused no agent cycling with either fallback setting.
- The final backend suite passed 84 tests, all three original defensive scenarios passed, and TypeScript, production build, original Chrome smoke and recovery Chrome checks passed. See [P1](P1.md) for per-scenario timing, sample sizes and traceability.


### P2 comprehensive evaluation, hardening, and submission readiness

- Audited server, authentication, workflow state machine, SQLite transactions, request body limits, Ollama stream handling, and frontend evidence on `feature/competing-agents`.
- Added `RequestBodyLimit` (256 KB) in `server/app/request_limits.py`, WAL read-snapshot `BEGIN` in `server/app/db.py`, fixed `reap()` in `server/app/workflow.py` so an elapsed Planner deadline does not terminate a workflow with an active child stage when `recovery_enabled=False`, and scoped `throttle()` in `server/app/security.py` by source IP to prevent unauthenticated per-agent lockout.
- Added 6 targeted P2 regression tests (`test_backend.py` and `tests/test_p2_hardening.py`). Full backend suite passed **90/90** in 46.62s; all three defensive runners and `attacks.run_all` passed (3/3).
- Executed isolated concurrency (1, 2, 5, 10 simultaneous requests), scalability (3, 6, 10, 20 authenticated workers with `psutil` RSS/CPU), comparative architecture (Configs A/B/C + availability), 20 warm live `qwen3:4b` runs (20/20 published, 60/60 LLM steps, 0 retries/fallbacks, mean 7,301.55 ms), 10 deterministic recovery scenarios, and 10 live `qwen3:4b` recovery trials (3 rounds × 3 eligible + 1 emergency stop).
- Verified `npm run typecheck`, `npm run build`, basic/competitive/recovery Chrome smoke tests, `pip_audit` (0 CVEs), `npm audit` (0 CVEs), `git ls-files` secret scan (0 findings), and a clean temporary checkout installation and test run.
- Published [P2](P2.md), [p2_evaluation_results.json](p2_evaluation_results.json), [p2_metrics.csv](p2_metrics.csv), and 5 SVG charts under `docs/charts/`.
