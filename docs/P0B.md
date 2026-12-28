# P0B · Competitive agent network

The feature extends the local launcher. It reuses the existing secure enrollment, independent validation, reward settlement and recorded discovery ranking. The database schema requires no migration.

| Competitive slot | Synthetic owner | Identity directory under the runtime |
| --- | --- | --- |
| Planner | Owner A | `agents/planner` |
| Researcher A | Owner B | `agents/researcher` |
| Reviewer A | Owner C | `agents/reviewer` |
| Researcher B | Owner D | `agents/researcher-b` |
| Researcher C | Owner E | `agents/researcher-c` |
| Reviewer B | Owner F | `agents/reviewer-b` |

From the repository root on Windows:

```powershell
& .\.venv\Scripts\python.exe -m scripts.start_demo --dashboard --topology competitive
```

Run `.venv/bin/python -m scripts.start_demo --dashboard --topology competitive` on Linux or macOS. Omit the topology option for the three-worker preset. The competitive and basic presets recognize both registered spellings of the original Researcher and Reviewer roles. Switching presets does not rename profiles or reset data. Workers outside the selected topology stop receiving heartbeats when their launcher exits and become ineligible after the existing freshness window.

Every worker appends to its own `worker.log` in its identity directory. The directory path is part of the identity binding. The launcher rejects ambiguous registered names, shared keys, mismatched persisted profiles, unsafe directory names and duplicate synthetic owners in a topology. Enrollment tickets go to the corresponding child over stdin. Each child authenticates and heartbeats independently. After startup, a worker exit leaves the remaining workers online. The exited worker becomes ineligible when its last heartbeat ages out.

## Custom topology

Supply `--topology path/to/topology.json` with a `workers` array. Include at least one of each role. The following example uses the original identity directories and changes only the Researcher execution mode:

```json
{
  "workers": [
    {"name": "Planner", "owner": "Owner A", "role": "planner", "directory": "planner"},
    {"name": "Researcher", "owner": "Owner B", "role": "research", "directory": "researcher", "mode": "ollama", "model": "qwen3:4b"},
    {"name": "Reviewer", "owner": "Owner C", "role": "review", "directory": "reviewer", "mode": "deterministic"}
  ]
}
```

Add entries with unique names, synthetic owners and identity directories. `existing_name` optionally identifies a legacy registered spelling for that same role and owner. Per-worker `mode` and `model` override inherited launcher settings. Without overrides, the workers can share the local Ollama service through the P0A configuration. The model service may queue concurrent work. Role execution, heartbeat, identity and logs remain per worker.

## Verify competition

```powershell
& .\.venv\Scripts\python.exe -m pytest -q -s tests/test_competing_agents.py
```

The real-process test earns reputation in the three-worker runtime, stops the network, expands that same runtime, and resumes enrollment. The incumbent Researchers and Reviewers beat eligible 50-point newcomers with their persisted 55-point scores. It temporarily suspends incumbents to exercise the other genuine workers and asserts that all six authenticate and submit validated artifacts. Separate six-identity validation fixtures verify that incorrect research drops from 50 to 40 and loses the next selection to an eligible 50-point researcher. A correct Reviewer rejection earns 55 and keeps the next opportunity. An incorrect approval drops the Reviewer to 40, and the other Reviewer at 50 is selected. Those negative fixtures run against isolated FastAPI and SQLite instances.

The initial equal-score order depends on each runtime's independently generated fingerprints. The dashboard shows the actual selected agent, eligible alternatives, saved trust scores, and the tie break where applicable.

## Verification record

- Pre-change baseline on P0A commit `52dd24d`: 62 backend tests passed. The post-change suite passed all 72 tests, including shutdown of one challenger followed by a verified workflow using the workers still online.
- The existing combined defensive runner passed all three scenarios. TypeScript and the production build passed with the existing Vite warnings.
- The basic Chrome smoke test passed. A separate fresh competitive Chrome run showed all six registered profiles, two eligible Researcher alternatives and one eligible Reviewer alternative, and a verified Case D report with Planner, Researcher and Reviewer execution recorded as local Qwen3:4b.
- Verification used temporary runtimes. The existing database and stable `main` remained untouched.
