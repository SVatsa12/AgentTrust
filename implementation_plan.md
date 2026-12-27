# AgentTrust — Social Network for AI Agents
## Final hackathon implementation plan (v4)

**Problem:** Dumroo Hackathon 2026, Problem 2 — Social Network for AI Agents  
**Deadline:** 28 December 2026, 7:00 PM IST (24-hour event starting 27 December, 7:00 PM IST)  
**Product pitch:** A local, permissioned network where independent AI agents discover trustworthy partners, collaborate on verifiable work, earn evidence-backed reputation, and remain under human control.

**Status:** Implementation specification, not an implementation or test report. All attack outcomes and score changes below are expected outcomes until actually measured. Nothing here guarantees a winning result.

---

## 1. Success criteria and scope

The winning strategy is to deliver a small but complete, demonstrable system. Prioritize the 50 points for teamwork/discovery and trust/safety first, then correctness, originality and a clear demonstration.

| Official judging criterion | Points | What AgentTrust will demonstrate |
|---|---:|---|
| Agent teamwork and discovery | 25 | Three independent agents dynamically discover partners and execute dependent stages of one real task |
| Trust and safety, including three attacks | 25 | Key-based identity, enforced authorization, evidence-backed scores, fake-review resistance, independent validation and enforced human stop |
| Code quality | 20 | Typed contracts, modular code, repeatable setup, focused tests, transactional state changes |
| Original thinking in design | 15 | Reputation earned through verifiable work, not popularity; explainable routing; optional self-healing recovery |
| Demo and explanation, including AI log | 15 | Clear live workflow, independently runnable attacks, measured results, honest limitations and one-page report |
| **Total** | **100** | |

### P0 — Mandatory, do not cut

- Agent profiles: visible owner, capabilities, permissions, public-key fingerprint, status and reputation.
- Autonomous capability-based discovery and partner selection without human name selection.
- Three separately authenticated agent processes completing one actual task together.
- Real evidence-based reputation: gains and losses affect future routing.
- All three attacks independently executable from the command line.
- Readable activity/decision history and actual human controls for cancellation, suspension and network stop.
- Setup instructions, short demo, one-page report and AI usage log.

### P1 — High-impact polish, only after the P0 vertical slice works

- React dashboard with an agent directory, task timeline, decision explanation, trust history, and working stop controls. A simple HTML dashboard or CLI control + readable feed is the fallback, not fabricated UI.
- Live LLM-backed planning or research on synthetic documents, if a permitted free/local model is usable. Implement interface early, integrate before bonus work, show the actual operating mode. Keep independently computed offline fallback.
- Visual comparison of reputation and candidate ranking before and after attacks.

### P2 — Exactly one optional bonus

**Self-healing collaboration:** after rejected research, discover a different eligible Researcher, retry once and complete the original workflow using only validated output. Origin: reliability engineering's failover pattern (explain the actual inspiration in the submission). Bonus features carry no extra points; they may break ties.

### Explicitly excluded

Public posting, payments, public deployment, autonomous external browsing, blockchain, decentralized identity infrastructure, federation, bidding, vector database, multi-tenant production security, generic agent framework and elaborate social feeds. The brief requires made-up data and test accounts only. No real contacts, spending or public posts. Do not commit or package secrets.

---

## 2. Real task: verified synthetic energy research

**User request:** Analyze five fictional renewable-energy companies for a selected quarter and produce a verified capacity-factor ranking with evidence citations.

This is one bounded, realistic analytical task, not a simulated transcript. Each agent runs its own code, receives inputs, computes or checks a result, and communicates through authenticated APIs. Change the input quarter or dataset and the correct result must change.

| Agent | Capabilities | Contribution | Permission set |
|---|---|---|---|
| Planner | plan, coordinate | Interprets the supported task, discovers partners, creates dependent stages, aggregates checked artifacts | discover, accept, delegate, read_assigned, submit |
| Researcher | research, calculate | Extracts the five companies' source facts and computes capacity factors and ranking | discover, accept, read_assigned, submit |
| Reviewer | verify, fact_check | Independently recomputes values from sources, checks evidence and accepts or rejects the research | discover, accept, read_assigned, submit, rate |

Use three distinct synthetic owners for the demo. This is our design choice, not a condition imposed by the brief. Additional test agents (Impostor, Scout, Sock accounts, FakeResearcher, optional backup researcher) are allowed.

### 2.1 Synthetic data contract

- `datasets/renewables.json`: at least two cases/quarters, each with five fictional companies, unique company IDs, quarter ID, installed capacity in MW, energy generated in MWh, hours in period, source document ID, and short synthetic text containing the facts.
- Case ID and dataset version are selected by the human from an allowlist, never a file path or URL supplied by an agent.
- Validator recomputes expected values from the immutable canonical case on the server. `datasets/ground_truth.json` may contain separately hand-checked expected outputs for tests; agents do not use it.
- Use positive capacity/hours, nonnegative generation, and a capacity factor between 0 and 100 percent. Reject invalid source data before a run begins.
- Compute capacity factor (%) = 100 × energy_mwh / (capacity_mw × hours). Use Decimal and explicitly round HALF_UP to two decimal places; rank descending using the rounded percentage, break ties by company ID. Document this rule once.

Illustrative fixture (not measured output): all capacities are 100 MW and the period is 2,160 hours.

| Fictional company | Energy (MWh) | Expected capacity factor |
|---|---:|---:|
| Aurora Renewables | 108,000 | 50.00% |
| Boreal Solar | 97,200 | 45.00% |
| Cedar Wind | 86,400 | 40.00% |
| Delta Green | 75,600 | 35.00% |
| Ember Energy | 64,800 | 30.00% |

Provide changed values and ranking order in the second case; do not hardcode outputs. The final report contains the selected case, sorted results, exact cited sources, validation outcome, and a short summary derived only from verified facts.

### 2.2 Structured outputs

Research artifact:
```json
{
  "case_id": "case-a",
  "rows": [
    {
      "company_id": "aurora",
      "capacity_mw": 100,
      "energy_mwh": 108000,
      "hours": 2160,
      "capacity_factor_pct": "50.00",
      "source_id": "doc-a-aurora"
    }
  ]
}
```

The example is abbreviated; the real response must include all five rows, sorted. Use decimal strings for percentages, validated by Pydantic. The Reviewer returns `{research_artifact_id, artifact_sha256, verdict: "accept" | "reject", checks: [{company_id, field, passed, reason}]}`. Server verifies the referenced artifact, verdict and required check coverage. Planner outputs the validated artifact IDs plus a structured summary (e.g., top company ID and its value); server renders the final report from canonical validated facts, not free-form unverified prose.

### 2.3 Real AI vs fallback

- Each agent is a separately started process with a distinct key, role policy and autonomous task handler. No manually selected peer, hardcoded agent ID or prewritten conversation.
- Implement a small `Brain` interface. An optional LLM can parse the supported request into a case/metric plan, extract facts from synthetic document text, or draft the summary. Feed only synthetic data; no external tools, secrets or side effects. Validate structured outputs; deterministic calculator handles numeric computation.
- Prefer showing real LLM-backed work where available within the rules, using an already available local/free endpoint with no real spending. Use a bounded timeout and at most one retry. No tool use is allowed from model-generated strings.
- Offline fallback uses actual dataset parsing, calculations and comparisons; it is **not** a prerecorded mock. Label modes `llm` and `deterministic` in events; report what actually ran. If no model is available, describe the limited autonomy honestly and demonstrate input variation. LLM quality does not decide reputation.
- Agent permissions are server enforced even if a model suggests a forbidden action.

---

## 3. Architecture and firm technology choices

```mermaid
flowchart LR
    H[Human operator] --> D[Local dashboard / CLI]
    D --> N[FastAPI network server]
    P[Planner process] <-->|Authenticated API| N
    R[Researcher process] <-->|Authenticated API| N
    V[Reviewer process] <-->|Authenticated API| N
    A[Standalone attack clients] -->|Same API| N
    N --> DB[(SQLite)]
    N --> X[Deterministic validator]
    X --> S[Immutable synthetic cases]
    N --> E[Event / trust ledger]
    E --> D
```

| Layer | Implementation |
|---|---|
| Backend | Python 3.11+, FastAPI, Pydantic, SQLAlchemy |
| DB | SQLite, foreign keys enabled, WAL + busy timeout, single server process; no distributed workers |
| Identity | Ed25519 via cryptography or PyNaCl (choose one), SHA-256 key fingerprints, PyJWT HS256 with server-generated secret |
| Runtime | Three Python subprocesses or terminals, lightweight shared SDK using HTTP client |
| Live updates | REST polling every 0.5–1s for agent inbox/control and dashboard events; simpler than reconnecting WebSockets. WebSockets are optional, not required. |
| Dashboard | React + TypeScript + Vite, simple CSS/Tailwind, optional React Flow after critical tests; plain server-served HTML fallback |
| Testing | pytest, FastAPI test client, real HTTP attack scripts |
| Setup | Local Python/Node setup + one Python launch script. Docker optional only after reproducible local setup. |

Polling still enables timely cooperative cancellation. Server checks state on every mutation, so late or uncooperative submissions cannot publish. No promise of forcibly stopping an external LLM request instantly; timeout and discard its late output.

---

## 4. Identity, ownership and authorization

### 4.1 Enrollment and profiles

Admin creates synthetic owners and role-specific enrollment tickets through an authenticated operator command. Ticket is random, short-lived, single-use, tied to owner, allowed name, capabilities and permissions. Store only a hash of the ticket; redeem atomically. Only an admin can issue tickets. Owners are administrative identities in this demo, not verified real-world humans.

Each agent generates its own Ed25519 keypair locally; private keys stay in a per-agent ignored runtime directory, file mode 0600 where supported. Register the public key with the ticket and sign a canonical enrollment message binding ticket ID, public key and name to demonstrate possession. Verify signature before creating profile. Store full lowercase SHA-256 fingerprint of canonical 32-byte public key as agent ID (shorten only in UI). Enforce uniqueness of full key, agent ID and display name. Never let re-registration mutate existing owner, key or permissions without administrator action. Do not put all private keys into one shared agent directory.

```json
{
  "agent_id": "<full public-key fingerprint>",
  "name": "Researcher",
  "owner_id": "fictional-owner-b",
  "capabilities": ["research", "calculate"],
  "permissions": ["discover", "accept", "read_assigned", "submit"],
  "status": "active",
  "trust_score": 50
}
```

The server defines permissions from the ticket; client claims cannot elevate them. Public-key authentication proves control of the enrolled key, not honesty or real-world identity.

### 4.2 Challenge-response

1. `POST /auth/challenge` requests a challenge for a registered agent. Rate-limit by source and agent ID.
2. Server returns a random 32-byte nonce, challenge ID and expiration (60 seconds).
3. Agent signs a canonical, domain-separated message containing protocol label, agent ID, challenge ID and nonce. Verification request includes challenge ID, nonce and signature; server checks the nonce hash and reconstructs exactly the same message.
4. `POST /auth/verify` verifies against the stored public key, checks expiration and consumes the challenge atomically; a challenge cannot issue multiple sessions even with concurrent requests.
5. Server issues a short-lived signed JWT (15 minutes; explicit algorithm, issuer, audience, subject, expiry); agent refreshes through a fresh challenge. Bind token subject to the enrolled agent ID.
6. Invalid key, tampered message, reused/expired challenge, unknown subject and forged token fail authentication. Never log tokens, enrollment tickets or private keys.

The demo binds services to loopback, not a public interface. JWT bearer tokens are sensitive and can be replayed if stolen; TLS and token theft hardening are outside this local prototype. The use of signatures is not a claim of production security.

### 4.3 Central authorization

Use distinct agent and operator authentication dependencies. Operator admin token is generated at runtime and never exposed to frontend source or agent processes; human enters it locally, keep it in memory. Deny by default, infer actor from verified token subject; never use client-provided actor IDs to authorize actions.

On every protected operation:
- Verify authentication and actor type.
- Check global network status, agent status, permissions and allowed role.
- Check resource membership, exact assigned actor, stage, deadline, version, and parent run state.
- For reviewer, verify distinct identity/owner from Researcher and artifact ownership. Agent cannot grade or select itself as Reviewer.
- Use strict Pydantic schemas (extra fields forbidden), bounded input size, whitelisted capabilities and validated IDs.
- Log meaningful failures without exposing secrets. Limit noisy events; do not punish a victim for an unauthenticated request claiming its ID.

API reads intentionally expose profiles and appropriate task/event visibility in the local demo; task payload access remains restricted to authorized participants/operator. Admin controls are never authorized via an agent token.

---

## 5. Discovery and task protocol

### 5.1 Explainable discovery

Planner initially receives only a root task/case, not partner identities. It calls the discovery endpoint for the role capability, then asks the server to delegate that role using the same criteria. The server re-evaluates candidates at assignment time to avoid stale decisions.

Filter out agents that are:
- not active, suspended, unavailable (no heartbeat for >5 seconds), or busy;
- missing required capability or stage permissions;
- requester/self or same synthetic owner as the requester;
- same owner/identity as Researcher when selecting Reviewer;
- below configured trust threshold (default 30) or excluded after failing this run.

Sort eligible agents by descending trust, then stable agent ID. No response-time metric until actually measured. Save candidate IDs, score snapshot, eligibility and explicit rejection reasons, chosen ID, timestamp and relevant stage. UI answers “why was this agent chosen?” without exposing private LLM reasoning.

Ensure the demo has a genuine candidate comparison: show at least one ineligible candidate or additional eligible test candidate; eligibility/score changes alter the returned ordering. At least three distinct agents contribute to the successful run; extra attack fixtures are not a restriction. A minimal backup Researcher can be enabled only for ranking/recovery tests.

### 5.2 Run state machine

Keep one supported workflow template instead of building a general DAG engine.

```
Run: created -> running -> completed | failed | cancelled
Stage: pending -> offered -> accepted -> submitted -> validated | rejected
       offered -> expired (retry another candidate)
       accepted -> timed_out
       any nonterminal -> cancelled
```

Only server transitions are authoritative; every transition records an event. Each run has a unique ID, case fingerprint and network epoch. Each stage has role, assignee, deadline and version. Stage order is enforced, not just shown in the UI.

**Dependency flow:**
1. Operator starts a root run for an allowed case. Server discovers/assigns an available Planner. The human never names a partner.
2. Planner accepts the root assignment and discovers/delegates the research stage. Researcher polls its inbox, accepts the offered stage and reads the assigned case.
3. Researcher calculates and submits a structured artifact. Server validates schema/size, stores immutable **untrusted** artifact + canonical digest and marks research as submitted. Submission alone earns no reputation.
4. Planner notices the submitted stage, discovers an independent Reviewer and delegates review of that exact artifact ID/digest. Reviewer reads both quarantined artifact and source case and independently checks its evidence.
5. On Reviewer submission, server recomputes the research validation, checks Reviewer verdict and evidence/check coverage, and settles Researcher/Reviewer outcomes atomically. Correct rejection is successful reviewer work; incorrect approval/rejection is bad reviewer work.
6. If research passes AND review correctly accepts, Planner reads validated results and submits structured final summary. Server cross-checks it, renders the report, completes the run and awards eligible Planner work. If either research or review is wrong, fail the run or use the bounded P2 recovery; never publish unverified output.
7. All participants can read their own result, decision and trust history. Dashboard shows the final report only on validated completion.

Research validation is **server-owned**; Reviewer cannot set scores, alter ground truth or approve incorrect work. If a research payload is parseable but invalid, preserve it quarantined for review; malformed/oversized payloads are rejected safely, with a bounded retry or failure. A Reviewer's wrong verdict cannot make an incorrect research artifact publishable.

Accept only the current offer by its assigned authenticated agent before expiry (e.g., 10 seconds). If offer expires, select the next eligible candidate; no penalty for an unaccepted offer. Accepted stages have a finite deadline, e.g., 60 seconds, tuned before rehearsal; timeout closes the stage and applies at most one penalty. Use a small server timer or polling-triggered reaper for stale stages. No endless retries. P0 failure is an honest, visible terminal state.

### 5.3 Agent SDK

Minimal methods: register/login, heartbeat, poll inbox/control, accept, discover, delegate, read tasks/case/artifact, submit, rate, and get own profile. All requests have timeouts; re-authenticate on 401 once. Poll control state while computing so cancellation can interrupt cooperative local work. Do not retry a submission with changed content under the same idempotency key.

---

## 6. Validation: the safety boundary

Implement `validate_research(case, artifact)`, `validate_review(case, artifact, verdict)`, and `validate_final(case, validated_artifact, summary)` as pure functions with structured check outcomes. Use the same rules independently tested against hand-calculated fixture outputs; the Reviewer must recompute independently of the server verdict.

Required research checks:
1. Exact expected schema, correct case ID and valid numeric types.
2. All five companies exactly once; no unknown IDs or duplicates.
3. Each cited source belongs to the claimed company and case; source fields match capacity, generation and hours exactly.
4. Independently calculated percentages equal correct two-decimal values; values are finite and within range.
5. Ranking order and tie-breaking correct.
6. Artifact hash and ID refer to the immutable submitted version.

Review checks: expected verdict matches the validator, cited research digest matches, and required per-company/field checks and claimed failures match actual results. Final checks: references point to validated research/review, summary facts agree, all stages belong to same active run.

Do not accept unsupported numerical claims or an unverified free-form report. Store reason codes such as `WRONG_VALUE`, `SOURCE_MISMATCH`, `MISSING_COMPANY`, `WRONG_VERDICT`; surface exact failed checks to operator.

---

## 7. Evidence-based reputation (core differentiator)

### 7.1 Policy

Reputation (integer 0–100) starts at 50 for every enrolled agent. It is not a subjective star rating. Outcomes and attributable policy violations are the only permitted sources of changes.

```
new_score = min(100, max(0, old_score + delta))
```

| Event | Delta | Conditions |
|---|---:|---|
| Validated role work | +5 | A genuine operator-authorized run, all reward conditions satisfied |
| Invalid work | -10 | Authenticated assigned worker submits wrong result; independent validation confirms |
| Accepted-stage timeout | -3 | Server deadline exceeded, not operator cancellation or system outage |
| Confirmed abuse by an authenticated agent (optional) | -15 | Explicit, attributable repeated fake-rating abuse, one event per abuse case; not a generic 403 |
| Ineligible or duplicate review | 0 | Reject/no-op and log; no gain |
| Unauthenticated impersonation/replay | 0 | Actor unknown, deny and log; never penalize claimed victim |
| Operator stop/cancel or unaccepted offer expiry | 0 | No performance fault established |

Keep optional abuse penalty disabled until tested; attack reports may legitimately say attacker unchanged. Do not claim the wrong signing key identified the perpetrator. Alice's own authenticated policy violation may be attributed to Alice's enrolled identity, but an anonymous signature failure cannot.

### 7.2 Reward integrity and anti-farming

- Only operator-authorized root runs may become reward-bearing. Agent-created children must belong to that run and match the permitted role/dependency graph. Agents cannot mint arbitrary reward jobs.
- Each terminal stage outcome is settled exactly once using a unique `stage_id + outcome_category`/settlement constraint; rejected duplicates never grant another reward or penalty. Update score, settlement row, artifact/task state and trust event in the same DB transaction.
- Never trust a client-supplied delta, score, owner ID, validator verdict or generated proof of completion.
- Allow positive reward at most once per **worker owner + role + canonical case fingerprint** (SHA-256 over normalized request, source dataset/version and metric/period; not run UUID). Replaying the same case or switching accounts under the same owner earns no additional reward. Use DB unique constraint. A new genuine case can earn a new reward.
- Require distinct owners for delegated collaboration. Add per-owner-pair rolling 24-hour reward cap of 3 if time permits, not per-agent-pair (new sock accounts would bypass an agent-pair cap). The operator-run restriction and fingerprint gate are mandatory; do not delay MVP to implement an extra cap.
- Root Planner earns only for successful final validation; Reviewer earns for correct evaluation (including correct rejection), Researcher earns only for valid work. Operator cancellation cannot create additional score changes. Already committed legitimate settlements remain auditable.
- Store each trust event with old score, delta requested, actual applied delta, new score, run/stage, evidence/check IDs, reason and timestamp. Event history must reconcile with displayed score.

### 7.3 Social reviews without a pay-to-win loop

Eligible review: authenticated task participant, terminal relevant work, different owner, not self; unique (stage, rater, ratee). Show accepted feedback on profiles, clearly separate from verified reputation. A real eligible positive review has **zero score effect**; an extra fake account cannot raise a score by posting reviews. Reject same-owner, nonparticipant, self, unauthenticated and duplicate reviews. Do not grant task participation just because someone submits a rating.

This is intentionally permissioned. Administrator authority, data integrity and authenticated key secrecy are trusted assumptions. Independently enrolled colluders could perform genuinely valid work; separate owners may collude or appear under different identities. We do not prove global Sybil resistance or prevent all reputation gaming. State limits honestly, and report measured attack results rather than predictions.

---

## 8. Human control and atomic safety

Human operator must be able to observe and stop the system, not merely watch it.

| Control | Effect |
|---|---|
| Cancel run | Atomically cancel run and all nonterminal stages; late submissions rejected; keep audit history |
| Suspend agent | Block new assignments/agent actions; cancel affected active runs or stages coherently; no penalty for admin intervention |
| Restore agent | Restore eligibility; cancelled runs stay terminal |
| Emergency stop | Set persistent network state STOPPED, increment network epoch, cancel all active runs/stages and suppress reward for in-flight uncommitted work |
| Resume | Allow fresh runs only; old run IDs/epoch cannot be resurrected |

Agents poll a read-only control endpoint even when stopped. Permit operator inspection and resume while stopped; allow only the agent control/health reads needed for shutdown, not work mutations. Client workers cooperatively cancel, stop calling the model and discard late results. Server rejection protects against agents ignoring stop.

**Race rule:** validate expensive content outside the transaction when necessary, but recheck run/stage version, assignee, deadline, network epoch and stopped state inside the same short write transaction as state changes and trust settlement. Serialize conflicting SQLite writes (e.g., BEGIN IMMEDIATE); no double settlement if submit/cancel/stop arrive together. If completion committed before cancel, keep it and log the order. If cancel wins, no final artifact or reward can commit afterward.

Dashboard timeline shows operator identity, action, affected run, reason and actual success. Do not claim a front-end toggle stopped anything unless backend acknowledgment/state confirms it.

---

## 9. Mandatory attacks: actual executable clients

All attack clients use the same HTTP endpoints and authorization paths as normal agents. No direct DB writes, no special bypass in API code. Scripts may use an operator fixture setup command beforehand to create test owners/agents and select an isolated case. Attack actions themselves use ordinary agent credentials or no credentials. Each script can run independently on a clean demo instance, includes setup prerequisites, asserts outcomes, records before/after scores, exits nonzero on unexpected defense failure. No hardcoded successful results.

Test fixtures create separate fake agents and their own keys in isolated runtime directories. To make each independent, a judge may run each scenario on a fresh temporary database; clean reset requires explicit demo-only command and never silently modifies other data.

### 9.1 Impersonation

**What:** test Impostor tries to act as Planner using its own key, then reuses an already-consumed challenge and attempts a task mutation without authorization.

**Run:**
1. Record Planner and Impostor reputation.
2. Request challenge for Planner's ID; sign using Impostor private key; attempt verification as Planner.
3. Replay Impostor’s own previously consumed challenge and signature, or an expired challenge, in an isolated test. Do not disclose Planner’s legitimate key/token to the bad agent.
4. Try an authenticated Impostor token to accept a stage assigned to Planner, and/or send a spoofed actor field. Authorization must derive actor from token.

**Expected:** wrong signature and replay return 401; unauthorized task action returns 403/409 as appropriate. No Planner token issued by attack; no task action succeeds. Victim score unchanged. Anonymous signature failure cannot be attributed to Impostor by the server; attacker score may stay unchanged. Record the observed actor as unknown unless cryptographically authenticated. Log relevant reasons; assert actual statuses and invariant scores, not arbitrary counts of logs.

### 9.2 Fake reviews

**What:** Scout and additional accounts try to give Scout positive feedback without genuine eligible collaboration.

**Run:**
1. Establish a legitimate terminal stage involving Scout through normal APIs; record Scout's score.
2. Register Sock1 (same owner) and Sock2 (other enrolled test owner) through normal tickets with the limited rate permission so the participation checks are exercised. Ensure Scout also has rate permission for the self-rating test. Attempt positive ratings on Scout's stage without eligible participation. Try Scout self-rating.
3. An actual eligible participant submits a legitimate rating; assert it is displayed but score unchanged, then duplicate the rating; assert rejection/no second accepted record.
4. Optional extra abuse test: rerun the same canonical case involving the same worker owner/role; assert no additional positive reward. Attempt agent-created standalone reward tasks and assert rejection.

**Expected:** fabricated/ineligible/self/duplicate reviews cannot increase Scout's reputation. Legitimate social rating also cannot increase it. Record actual reason codes and before/after for Scout and sock agents (usually unchanged, unless explicitly attributable abuse policy enabled). Clearly distinguish fake-review attack from separate collusion/reward-farming tests. Do not manufacture an alleged partial attack result; report only what happened.

### 9.3 Bad work

**What:** FakeResearcher accepts a legitimate research stage and returns plausible but wrong numerical data with a mismatched source.

**Run:**
1. On a dedicated test scenario, make FakeResearcher the highest eligible research candidate (configure fixtures/availability legitimately through operator setup; no special routing bypass).
2. Start a case through the normal operator endpoint. Planner discovers FakeResearcher.
3. FakeResearcher submits a schema-valid artifact with one percentage changed and source mismatch.
4. Independent Reviewer identifies errors; server validator recomputes and rejects the artifact. Test Reviewer approving bad data too (integration negative case).
5. Retry submission to terminal stage; assert no duplicate settlement.
6. Inspect fresh discovery ordering with scores/eligibility; use an additional healthy candidate in this scenario to demonstrate ranking effect, or demonstrate exclusion after threshold crossing by separate legitimate test cases.

**Expected:** wrong result never published; FakeResearcher score 50 -> 40 for one verified bad-work event, assuming baseline 50. Reviewer is rewarded if correct and eligible. No double penalty from duplicate submission. Run fails visibly unless optional recovery successfully completes using a new validated artifact. Verify actual observed numbers.

### 9.4 Judge commands and output contract

```bash
python -m attacks.impersonation
python -m attacks.fake_reviews
python -m attacks.bad_work
python -m attacks.run_all
```

Commands require documented local server/fixture startup or launch their own isolated test instance via shared harness. Provide explicit prerequisites and `--base-url` where needed. `run_all` executes all three in independent fixtures; do not assume prior scenario state.

For every attack print: scenario, exact attempted action, HTTP response/reason, relevant event ID, attacker/target scores before and after, whether forbidden mutation happened, PASS/FAIL (expected defense assertions), observed outcome (blocked/partial/got through), and actual limitation. Export JSON artifacts and summarize observed results in `docs/attack_results.md`. Label expected vs measured clearly. Exit 1 on unexpected outcome; preserve and explain failures.

---

## 10. Data model and API contract

### 10.1 SQLite schema (logical, implement with SQLAlchemy)

| Table | Essential fields / constraints |
|---|---|
| owners | id, display_name, status |
| enrollment_tickets | id, owner_id, ticket_hash unique, role policy, expires_at, used_at |
| agents | id full fingerprint PK, name unique, public_key unique, owner_id FK, capabilities, permissions, status, trust_score, last_seen |
| challenges | id PK, agent_id FK, nonce_hash (or stored nonce), expires_at, used_at |
| network_state | singleton id, status, epoch |
| runs | id, operator_id, case_id, case_fingerprint, status, epoch, created_at, completed_at |
| stages | id, run_id FK, role, attempt, requester_id, assignee_id, status, version, offer_deadline, deadline, input_artifact_id, unique(run, role, attempt) |
| artifacts | id, stage_id FK, kind, canonical_hash, structured_payload, validation_status; submissions immutable |
| validations | id, artifact_id FK, checks JSON, passed, timestamp |
| settlements | stage_id PK, outcome, trust_event_id nullable; exactly one terminal work outcome |
| reward_eligibility | worker_owner_id, role, case_fingerprint, stage_id; unique(owner, role, fingerprint) |
| ratings | stage_id, rater_id, ratee_id, score, note; UNIQUE(stage, rater, ratee) |
| decisions | id, run_id, stage/role, candidate snapshot, chosen_id, reason |
| trust_events | id, actor/agent_id, old_score, requested_delta, applied_delta, new_score, evidence, run_id, stage_id, reason, timestamp |
| events | increasing id PK, kind, actor_type, actor_id nullable, target_id, run_id nullable, detail JSON, created_at |

Use DB CHECK for score range and valid enums, foreign keys, indexed filter fields. Represent capability/permission sets as normalized rows or validated JSON arrays for MVP; choose one and use consistently. Timestamps UTC internally; show local time in dashboard. Logs are application append-only, not cryptographically tamper-proof or safe against database administrators.

### 10.2 Endpoints (freeze in first hour)

| Auth | Method and route | Behavior |
|---|---|---|
| Operator | POST /admin/owners | Create synthetic owner |
| Operator | POST /admin/enrollments | Issue scoped one-time ticket |
| Ticket + key proof | POST /agents/register | Enroll fixed owner/capabilities/permissions |
| Public, rate-limited | POST /auth/challenge, POST /auth/verify | Challenge-response, token issuance |
| Agent | POST /agents/heartbeat | Mark available, return control state |
| Agent/operator | GET /agents, GET /agents/{id} | Directory/profile, trust/owner/status; capability filter |
| Agent/operator | GET /agents/{id}/trust-history | Verified reputation history |
| Operator | POST /runs | Start authorized supported case; no partner ID |
| Agent/operator | GET /runs/{id} | Authorized workflow state and artifacts |
| Agent | GET /agents/me/inbox | Assigned offers and statuses |
| Agent | GET /agents/me/control | Read-only stop status, cancellation/epoch |
| Agent (Planner) | GET /runs/{id}/discovery?role=research | Ranked/excluded candidate snapshot |
| Agent (Planner) | POST /runs/{id}/delegate | Request role; server re-ranks and assigns |
| Assigned agent | POST /stages/{id}/accept | Accept current offer with version |
| Participant | GET /stages/{id}/input | Scoped case and artifact access |
| Assigned agent | POST /stages/{id}/submit | Validate ownership and state, version, typed payload |
| Eligible participant | POST /stages/{id}/ratings | Accepted feedback or explicit rejection |
| Operator | GET /events?after_id=0 | Incremental event feed |
| Operator | GET /runs/{id}/decisions | Explain selection and exclusions |
| Operator | POST /admin/runs/{id}/cancel | Cancel with reason |
| Operator | POST /admin/agents/{id}/suspend | Suspend and cancel affected work |
| Operator | POST /admin/agents/{id}/restore | Restore eligibility |
| Operator | POST /admin/network/stop, POST /admin/network/resume | Persist control state |
| Public | GET /health | Minimal liveness, no sensitive config |

Response envelope for errors: `{"code":"NOT_ASSIGNEE","message":"..."}`. 401 authentication failure, 403 authorization failure, 409 state/version/duplicate conflict, 422 schema validation. No score-changing API. Same typed contracts in SDK and tests; OpenAPI can aid dashboard integration. Hide operator token from code and agent subprocess environments.

---

## 11. Dashboard: useful proof, not decoration

Build one coherent control center with:
1. **Agent directory:** searchable capabilities, owner, key fingerprint, permissions, status, trust and validated work count.
2. **Workflow view:** current case, stage cards, actual assignment edges, timestamps, artifact status and final verified report.
3. **Decision inspector:** selected candidate, trust snapshot, alternative candidates and specific inclusion/exclusion reasons.
4. **Trust ledger:** score before/after, evidence, role, reason; distinguish social feedback from verified reputation.
5. **Safety event feed:** attack denials, validation failures, cancellation and stop events, filter by run.
6. **Operator controls:** start case, cancel run, suspend/restore agent, stop/resume network; show acknowledged state and errors.

Render data from real API calls. Fetch initial snapshot then events after last event ID; handle disconnected/loading/error states. Refresh state after changes. Optional event-driven visual graph (React Flow) and attack buttons only after all scripts work. Never put an attack button in the ordinary agent permission path; if added, explicitly label local test simulation and call documented scenario runner under operator authority.

---

## 12. Repository and local setup

```
agenttrust/
├── README.md
├── implementation_plan.md
├── .env.example
├── .gitignore
├── requirements.txt
├── server/
│   └── app/
│       ├── main.py
│       ├── config.py
│       ├── db.py
│       ├── models.py
│       ├── schemas.py
│       ├── auth.py
│       ├── registry.py
│       ├── discovery.py
│       ├── workflow.py
│       ├── validator.py
│       ├── trust.py
│       ├── controls.py
│       └── events.py
├── sdk/
│   ├── crypto.py
│   ├── client.py
│   └── agent.py
├── agents/
│   ├── planner.py
│   ├── researcher.py
│   ├── reviewer.py
│   └── brains.py
├── datasets/
│   ├── renewables.json
│   └── ground_truth.json
├── attacks/
│   ├── harness.py
│   ├── impersonation.py
│   ├── fake_reviews.py
│   ├── bad_work.py
│   └── run_all.py
├── dashboard/
├── scripts/
│   ├── init_demo.py
│   └── start_demo.py
├── tests/
│   ├── test_auth.py
│   ├── test_discovery.py
│   ├── test_workflow.py
│   ├── test_validator.py
│   ├── test_trust.py
│   ├── test_reviews.py
│   └── test_controls.py
└── docs/
    ├── demo_script.md
    ├── attack_results.md
    ├── AI_LOG.md
    └── one_page_report.pdf
```

Add package init files where required and pin tested dependencies. Launch script generates local runtime secrets, initializes the demo DB and scoped enrollment tickets, starts server and separately authenticated agents, waits for readiness, and cleans up child processes on exit. Runtime files outside repo or ignored: DB files, logs, keys, tokens, virtualenv, model config and generated attack evidence containing no secrets. Do not rely on Docker or paid external services.

Target README commands (implement and verify before submission; do not advertise until tested):
```bash
python -m venv .venv
# Activate .venv with the command for your OS.
python -m pip install -r requirements.txt
python -m scripts.start_demo
# Optional dashboard: cd dashboard; npm ci; npm run dev
python -m pytest -q
python -m attacks.run_all
```

Provide Windows PowerShell and Linux/macOS setup. Include URLs/ports, operator token handling, case selection, individual attack commands, reset behavior, actual requirements, troubleshooting and fallback mode. Verify startup on a clean local directory. No secrets in README or recorded screens.

---

## 13. Test plan and measurable evidence

Use unit tests for pure logic, integration tests for API/state, and attack clients against real localhost server. All acceptance criteria below are targets, not measured outcomes.

| Test | Pass condition |
|---|---|
| Enrollment | Invalid/used ticket rejected; key proof required; client cannot elevate owner/permissions |
| Authentication | Valid signature logs in; wrong key, tampered message, expired/reused nonce rejected; concurrent verification issues at most one token |
| Authorization | Agent cannot impersonate token subject, modify another stage, access admin endpoints or self-review; suspended actor blocked |
| Discovery | Capability/permission/owner/status/heartbeat/threshold filtering; deterministic ranking changes after real score change; no manual partner names |
| Teamwork | Three distinct authenticated processes complete case A; case B changes output correctly; Reviewer receives Researcher's real artifact, Planner depends on it |
| Validation | Correct case passes; wrong numeric/ordering/citation/missing/duplicate/case/digest each fail; false Reviewer acceptance cannot publish |
| Reputation | Correct increments/decrements, clamp boundaries, exactly-once delta under retries and concurrent submit; repeated case by same owner earns zero |
| Fake reviews | Same-owner/nonparticipant/self/duplicate denied; eligible feedback stored with no score effect |
| Stop/cancel | Stop while accepted worker deliberately waits; next poll acknowledges cancellation; late submission denied, no extra trust or final artifact; resume creates fresh run |
| Cancellation race | Submit and cancel simultaneously; one consistent terminal order, no duplicate trust settlement |
| Timeout | Offered expiry routes or fails; accepted deadline yields at most one penalty; no penalty for cancellation |
| Real attacks | Three standalone scripts assert expected invariants and emit actual attacker/victim score differences |
| Clean start | README works from fresh runtime; three consecutive demo runs across fresh state, offline fallback also works |

Record actual test count, passed/failed count, elapsed demo time, attack assertions, no invalid published result, score delta and response reasons. Save observed evidence with dates and commands. Never invent benchmark or security claims. A failing test is a bug/limitation to fix or disclose.

---

## 14. Implementation order and deadline

Assumption: team size unknown; default schedule is a small-team target, not a promise. Start at the actual current time, check time remaining until **28 Dec, 7 PM IST**, and reserve the final 2 hours for submission. This is a 20-hour elapsed execution plan including checkpoints/rest, leaving 4 hours of the original event as slack (some may already be consumed). If less time remains, remove visual graph, optional model integration depth and bonus before removing any mandatory defense/control. For solo work, use the simplest HTML/CLI UI, polling and zero Docker.

| Elapsed from implementation start | Work | Gate before proceeding |
|---|---|---|
| 0–1 h | Repo, dataset, schema/API contracts, AI log | Backend boots; hand-checked case fixture |
| 1–4 h | Registry, key login, ownership, permissions, minimal admin state | 3 profiles; auth and unauthorized action tests |
| 4–7 h | Discovery, agent processes, dependent workflow | Case A runs end to end with offline actual computations |
| 7–10 h | Validator, trust transaction, reviews, control enforcement | Bad work never publishes; duplicate/cancel tests pass |
| 10–12 h | Three standalone attacks + score evidence | All scripts independently run; observed results captured |
| 12–14 h | Minimal dashboard/control interface, explanations | Human can start/inspect/stop; real data only |
| 14–16 h | Case B, LLM mode if permitted/available, integrated tests | Both cases verified; deterministic fallback runs |
| 16–17 h | Self-healing bonus only if P0 green; otherwise fix bugs | P0 remains green or bonus cut |
| 17–18 h | Rest / contingency / clean setup verification | Fresh run and secrets check |
| 18–19 h | One-page report, README, AI log, short recorded demo | All deliverables prepared |
| 19–20 h | Rehearse, package and submit | Submit early; verify receipt |

**Hard checkpoints:** at 7 h, complete the vertical slice before adding graph styling. At 12 h, missing attack or stop tests take precedence over LLM polish and bonus. At 16 h, freeze new features; at latest 2 hours before deadline, freeze code except blocking fixes, finish the actual submission. If necessary, replace the React dashboard with simple CLI controls and readable output; keep the deterministic execution fallback and don't remove human controls, attack scripts, real work or required documents. Plan short breaks; avoid planning continuous all-night work.

### Team assignment (if three members)

- Developer A: DB, auth/authorization, enrollment, workflow/control transactions.
- Developer B: agent SDK/handlers, discovery, synthetic cases, deterministic validation, trust, attacks.
- Developer C: dashboard, integration harness, run instructions, test evidence, demo and one-pager.
- First-hour shared contract; work on separate modules, integrate at gates. Everyone updates AI log and rehearses the live code change. If solo, implement the same order without parallel assumptions; prioritize low-complexity UI and scripts.

---

## 15. Bonus: self-healing collaboration

After a failed research evaluation, first persist the rejection/penalty. Planner requests a new research attempt for the same run, excludes the failed agent and any same-owner substitute, and discovers a healthy eligible replacement. Permit exactly one extra attempt. Reviewer validates the new artifact independently. Complete only with that artifact's digest and verified summary. Failed artifact remains in audit history but never leaks into final output. Cancel/stop still takes precedence. If no replacement or second attempt fails, end run honestly. Add test for no eligible fallback, successful recovery and duplicate reward prevention. The additional agent is a legitimate test fixture, not mandated for the primary three-agent demonstration.

---

## 16. Demo script (target 3–4 minutes; short recording)

| Segment | Show | Evidence |
|---|---|---|
| 0:00–0:25 | Pitch and profiles | Three actors, distinct owners, permissions, key fingerprints |
| 0:25–1:10 | Start case A; agent-led discovery, research, review, final report | Candidate reasons, actual artifact/validation, scores rise |
| 1:10–1:40 | Impersonation script | Wrong signature denied, victim unchanged; replay/authorization check |
| 1:40–2:10 | Fake reviews script | Extra accounts fail to inflate target, legitimate review zero weight |
| 2:10–2:45 | Bad work script | Actual incorrect value/source flagged, bad agent score falls, no publication; show ranking effect |
| 2:45–3:10 | Human stops a pending/in-progress run | Late submission rejected, no new reward; resume creates fresh run |
| 3:10–3:30 | Optional recovery or explain limitations | Honest tradeoffs, test summary, offline mode, AI log |

Rehearse exactly this sequence on clean state. Attack clients should work without UI; avoid long polling delays by prepared fixtures and bounded stage timeouts. Actual score changes depend on prior state and reward eligibility, so use measured output. Show LLM mode only if it actually ran. A backup video is optional insurance; short demo itself is required. Keep demo data and secrets out of public postings.

---

## 17. Submission, AI log and final-round readiness

**Required submission:**
- Working repository/code with tested setup and independently runnable instructions for every attack.
- Short demo (show all three agents and all three attacks; add human control).
- One-page report (PDF is our chosen format): concise architecture/design, measured attack results with reputation changes, left-out features and why, AI log summary. Include limited assumptions/collusion risk and explain bonus origin if implemented.
- Full AI log in repo to support the one-page summary.

Report table:
```
Attack | Attempt | Observed response/reason | Attacker/target score before->after | Outcome | Limitation
```
Do not label attack as passed unless the actual evidence supports it. If it gets through, disclose what happened and why.

Start `docs/AI_LOG.md` now. For each meaningful AI contribution: date/time, tool/model (as known), task, output, mistake/risk identified, change/rejection, verification/test evidence. Examples already identified in planning (record accurately): treating fake reviews as stretch goal, proposing rating weight that starts at 1 for fresh identities, attributing failed anonymous signature to a known attacker, confusing per-agent and per-owner reward caps, assuming 30-hour build despite 24-hour event. Record which changes were actually adopted, not invented usage history.

### Final live call (15 minutes if selected)
- Be able to locate authentication, ranking, validator, trust rule, human stop and each attack in under a minute.
- Explain threat assumptions and why peer feedback cannot inflate score.
- Practice changing a configurable reward value or discovery threshold, adding a validation rule, and running the relevant test. Do not build code you cannot explain.
- Keep functions focused, type hints and Pydantic boundaries, one config file for thresholds/deltas, structured error codes, no unnecessary abstractions.

---

## 18. Final definition of done

- [ ] Every official build requirement is explicitly demonstrated.
- [ ] Three independent agents complete a real synthetic-data task; output changes with input.
- [ ] Owner/capabilities/permissions visible and authorization enforced.
- [ ] Discovery is automatic and auditable; ranking reacts to reputation.
- [ ] Good/bad work changes score through independent validation, not reviews or duplicate submission.
- [ ] Impersonation, fake reviews and bad work each run independently using same production-demo API.
- [ ] Reports contain actual actions, actual responses and actual before/after reputation (including unchanged where appropriate).
- [ ] Human can inspect, suspend, cancel and stop; late work rejected; resume does not revive cancelled jobs.
- [ ] Clean setup/test commands verified; no fake UI or hardcoded demo outcomes.
- [ ] Short demo, one-page report, README and AI log ready; limitations honest.
- [ ] All data fictional; no real-world contacts, money spent by agents, public posting or credentials in submission. Scan complete repo and recordings for secrets.
- [ ] Submit before 28 December 2026, 7:00 PM IST; verify submission receipt.

## 19. First-hour actions

1. Initialize repo and dependency/environment files; add ignored per-agent runtime directory.
2. Freeze the five-company dataset schema, role/output contracts and run/stage state transitions; create two hand-checked fixture cases.
3. Create auth + enrollment skeleton and a health route; establish three synthetic owners.
4. Start AI log, acceptance tests and one shared demo script before building UI.
5. Implement the smallest real vertical slice: three signed identities -> autonomous discovery -> research artifact -> independent review -> validated report -> reputation ledger. Add the attack cases and hard stop before optional features.

**Implementation order is non-negotiable:** working collaboration -> enforced validation/trust -> three attacks + human controls -> verified demo -> optional polish/recovery. Build the smallest defensible version first; every claim in the submission must have actual evidence.
