# P0A · Local Ollama integration and acceptance

Implementation branch `feature/live-llm-integration`. Stable `main` and `origin/main` remained at `c3f645c`. All live inference and browser verification used temporary AgentTrust databases and agent identities.

## Implementation checklist

- [x] Audited the Phase 2B adapter, existing agent handlers, validation, controls, dashboard, and baseline. Reused Ed25519 and JWT authentication, stage APIs, typed artifacts, discovery, validation, settlement, and audit events.
- [x] Added native, loopback-only Ollama inference with schema validation, request budgets, bounded output, retry classifications and explicit deterministic fallback.
- [x] Integrated the model into Planner delegation and review priority, source extraction with a Decimal calculator, and independent structured review.
- [x] Kept model actions within fixed capabilities. Preserved assignment authorization, cancellation, existing validator checks and the reputation calculation.
- [x] Displayed worker-recorded mode, model, attempt timings, fallback and review priority in the existing pipeline UI.
- [x] Compared both installed Qwen tags across all four cases, verified the negative and cancellation paths, reran regression and browser checks, and documented the results.

## Observed benchmark

Windows with Python 3.12.6 and Ollama 0.21.0. Models were the installed local `qwen3:4b` (ID `359d7dd4bcda`) and `qwen3:8b` (ID `500a1f067a9f`). This is a small, single-machine sample, not a performance guarantee.

Each model executed four independent operator workflows in one isolated runtime. Cases A and C started after model unload and a residency check. Cases B and D started while the model was resident. First-inference figures are the Planner request wall time, including model load where applicable. Role figures sum that step's attempt wall times. End-to-end time is operator creation through observation of the terminal workflow, with 100 ms polling. The cancelled and deliberate bad-work runs are excluded from these denominators.

| Metric | qwen3:4b | qwen3:8b |
| --- | ---: | ---: |
| Cold first inference, median (n=2 each) | 3.64 s | 8.06 s |
| Cold model load reported by Ollama, median (n=2 each) | 2.56 s | 4.73 s |
| Warm first inference, median (n=2 each) | 1.19 s | 3.06 s |
| Planner inference, median (n=4 each) | 2.15 s | 5.29 s |
| Researcher inference, median (n=4 each) | 3.06 s | 9.80 s |
| Reviewer inference, median (n=4 each) | 1.48 s | 3.36 s |
| Cold end-to-end, median (n=2 each) | 10.62 s | 24.05 s |
| Warm end-to-end, median (n=2 each) | 8.32 s | 18.66 s |
| Accepted structured outputs / attempts | 12/12 | 12/12 |
| Steps requiring retry | 0/12 | 0/12 |
| Steps requiring fallback | 0/12 | 0/12 |
| Independently validated artifacts | 12/12 | 12/12 |
| Published workflows | 4/4 | 4/4 |

The initial pilot used a verbose extraction schema. The 4B model needed a retry and deterministic fallback on Case C in that pilot. After changing native extraction to a compact, ordered numeric schema, both models met the same final reliability gates. The 4B model is the default for **opted-in Ollama mode** because it was faster on both cold and warm samples. Deterministic remains the default application mode.

[Per-run timing and control evidence](p0a_benchmark.json) · [Live negative review evidence](p0a_negative_review.json)

## Validation and cancellation evidence

In two separate SQLite fixtures, the Researcher artifact's final capacity factor was 30.01% where the original documents and permitted calculator give 30.00%. The production Reviewer handler used each local model once. Both models returned `accept`. Each verdict was submitted through the same FastAPI mutation and left an inference execution event, #17 in each fixture. The server recorded `WRONG_VALUE`, `WRONG_VERDICT`, and `CHECKS_MISMATCH`. Both runs failed and had no published report. The controlled false-approval test additionally verifies this path without requiring Ollama.

For each model, a separate isolated run was cancelled after the inference-start event, and another run was emergency-stopped after inference started. Each ended `cancelled` with no step result, artifact submission, or report. Emergency stop advanced the network from epoch 0 to 1. The stream test also verifies client stream closure when the control check invalidates the stage. Client cancellation closes the request; the design does not assume or require that a provider immediately stops computing.

Chrome verified a complete deterministic workflow smoke test, native Qwen 4B execution and validated publication, and a refused loopback endpoint that visibly fell back in all three roles and still produced a verified report. Only explicitly admitted structured values are used. Raw prompts, model traces and credentials are excluded from inference audit records; executed drafts contain scoped synthetic artifact data. Timing and execution mode are worker-reported, while server validation and publication are authoritative.

## Requirement traceability

| Requirement | Implementation file/function | Verification method | Actual result | Status |
| --- | --- | --- | --- | --- |
| Repository and Phase 2B audit, checklist, reuse existing architecture | This checklist, `agents/brains.py`, existing SDK and workflow contracts | Reviewed branch and baseline, reran backend | Initial baseline 53/53. Existing adapter contract and tests retained. | PASS |
| Work only on feature branch, preserve data and stable main | `scripts/benchmark_ollama.py:measure`, temporary browser runtimes | Compared main refs, exercised isolated launches | Local and remote-tracking main both remained at `c3f645c`. Live database and enrolled keys were not used. | PASS |
| Real local inference, bounded output, no hardcoded response or simulated live mode | `agents/ollama.py:Ollama` | Native benchmark and transport tests | 24 accepted real outputs across two installed models. Local URL, redirect, output limit and failure paths tested. | PASS |
| Actionable model plan consumed by the workflow | `agents/planner.py:plan`, `server/app/workflow.py:progress`, `stage_input` | Native workflows, scoped progress test, native Chrome | Both child stages were delegated and review consumed the persisted company priority. Chrome displayed the model plan. | PASS |
| Source interpretation and permitted calculation | `agents/researcher.py:research` | Both models on Cases A–D; independent validation | 8 native extractions reached validated research artifacts. Worker used Decimal calculations over model-extracted numbers. | PASS |
| Independent structured Reviewer verdict | `agents/reviewer.py:review`, `calculation_evidence` | Native positive and deliberate negative fixtures | 8 valid workflows used native review. Both native Reviewers also returned a genuine false approval on the deliberate bad work. | PASS |
| Preserve authentication, permissions, provenance and independent publication gate | `server/app/workflow.py:progress`, `assigned`, `submit`, existing `server/app/validator.py` | Scoped progress test, complete regression and defensive runners, real negative fixture | Non-assignee progress denied, out-of-case plan rejected, 8 valid reports published, 2 false approvals blocked. | PASS |
| Cancel and emergency-stop during inference, discard late work | `agents/ollama.py:while_current`, `sdk/agent.py:work`, existing controls and epoch checks | Two live control runs per model plus stream-closure and cancel/submit regressions | 4/4 live control runs cancelled; no result, artifact submission, or report. Test confirmed stream closure. | PASS |
| Explicit fallback, retries and error evidence | `agents/ollama.py:infer`, `server/app/schemas.py:InferenceAttempt`, role handlers | Runtime fault in Chrome; schema, timeout, unavailable, redirect, size and retry tests | Refused endpoint recorded unavailable attempts across 3/3 roles and published with deterministic fallback. Pilot fallback was also recorded. | PASS |
| Preserve reputation rules and avoid resets or regressions | Existing `server/app/trust.py:settle`, `tests/test_workflow.py` | Baseline comparison, full suite, repeat cases and isolated runtime | 62 backend tests passed, including the original 53 and 9 targeted additions. Existing settlement and validator logic were preserved. | PASS |
| Run all existing defensive scenarios | `attacks/` | Individual commands and combined runner | 1 impersonation, 1 fake-review and 2 bad-work cases passed. Combined 3/3 scenarios. | PASS |
| Compare both models and choose by measured performance and reliability | `scripts/benchmark_ollama.py`, `agents/ollama.py:DEFAULT_MODEL` | 4 workflows per model, 2 cold and 2 warm | Both 4/4 publication and 12/12 valid artifacts. 4B was faster across role and workflow medians and is the opted-in default. | PASS |
| Verify all available cases in both execution modes | Full backend workflow test and native benchmark | Cases A–D, both native tags and deterministic | Both native tags published all four; deterministic covered all four plus repeat reward checks. | PASS |
| Frontend mode, metadata, no redesign, production and browser verification | `dashboard/src/verification.tsx:Pipeline`, existing dashboard smoke | TypeScript, Vite, full offline smoke, focused native and fallback Chrome | All passed. Vite retained its existing chunk-size and dependency-directive warnings. | PASS |
| Documentation and requirement-by-requirement acceptance | `README.md`, this report, benchmark JSON, `docs/AI_LOG.md` | Checked results against serialized event samples and runner output | Commands, measurements, sample sizes, limitations and pilot corrections recorded. | PASS |

## Reproduce

From the project root with Ollama running and both models installed:

```powershell
& .\.venv\Scripts\python.exe -m scripts.benchmark_ollama --model qwen3:4b --model qwen3:8b --output .runtime/p0a-benchmark.json
& .\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider
& .\.venv\Scripts\python.exe -m attacks.run_all
npm.cmd --prefix dashboard run typecheck
npm.cmd --prefix dashboard run build
```

The benchmark uses fresh application state and unloads each selected model before cold samples. Use it while the local Ollama service is idle. The separate real negative-review check ran `bad_research_workflow` from `tests/test_ollama.py` once per model with `LLM_MODE=ollama` and a fresh temporary directory. The automated test invokes the same fixture with a controlled model approval.

The native request uses the documented [Ollama structured output format](https://docs.ollama.com/capabilities/structured-outputs) and [streaming response](https://docs.ollama.com/capabilities/streaming).
