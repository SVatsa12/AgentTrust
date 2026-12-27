# AgentTrust demo script

**Target duration · 3 minutes 40 seconds**

## Before recording

Install dependencies and build the dashboard using the [README](../README.md). In a fresh PowerShell terminal from the repository root:

```powershell
$env:RUNTIME_DIR = Join-Path $PWD ('.runtime\demo-' + [guid]::NewGuid().ToString('N'))
Remove-Item Env:DATABASE_URL,Env:LLM_ENDPOINT,Env:LLM_MODEL,Env:LLM_TOKEN -ErrorAction SilentlyContinue
& .\.venv\Scripts\python.exe -m scripts.start_demo --dashboard
```

Wait for the launcher to open the dashboard and for the network to show **Network running**. Open **Agent Directory**. Have a second, ready terminal in the repository root. On Linux/macOS, use the same commands with `.venv/bin/python` in place of the PowerShell Python invocation and set a fresh `RUNTIME_DIR` with `export`.

Capture the automatically signed-in page after the browser has cleared the bootstrap fragment. Keep the active runtime directory, developer secrets and clipboard out of the recording.

## 0:00–0:40 · Problem, solution, and agent profiles

1. Show the three profiles in **Agent Directory**. Select **Planner**, **Researcher**, then **Reviewer**.
2. Point to the synthetic owner, capabilities, permissions and the public-key fingerprint in the inspector.
3. Say: “AgentTrust lets agents find partners, prove identity and earn trust from work the server independently verifies. These three worker processes have distinct Ed25519 identities and role policies.”

## 0:40–1:45 · Live collaboration, validation, and reputation

1. Click **Live Run**, select **Case A** under **Synthetic case**, and click **Start workflow**.
2. Once it has a decision, click the **Discovery** pipeline step and expand a recorded decision. Point out the required capability, the selected agent, and an excluded candidate with its recorded reason.
3. Click **Research** and **Independent review** to show the recorded assignees. Expand a check under **Independent validation** once it has results.
4. At **Verified final report**, show Aurora at **50.00%** and a source citation. Expand a **Reputation outcomes** receipt. On a fresh runtime the validated stage moves its agent from 50 to 55. Explain that the same owner, role and case fingerprint can earn a positive reward only once.

## 1:45–2:55 · Three defensive verification scenarios

1. In the second terminal, run:

   ```powershell
   & .\.venv\Scripts\python.exe -m attacks.run_all
   ```

   The combined runner executes the three independent cases. The separate commands end in `attacks.impersonation`, `attacks.fake_reviews` and `attacks.bad_work`. Say that they use the same FastAPI code with HTTPX ASGITransport and isolated temporary SQLite. Show the actual result line for each.

2. Open **Attack Arena** and point to **Recorded Security Verification**. Briefly compare the three outcomes:
   - **Impersonation**. Wrong-key and replay requests received 401. Registered trust stayed at 50. Anonymous denials had no assigned identity.
   - **Fake reviews**. Self, same-owner and nonparticipant ratings were denied. One eligible rating was stored under concurrent duplicate requests. Recipient trust stayed at 50.
   - **Bad work**. **HTTP 201 — Artifact received** and **Publication blocked** describe different stages. The Researcher went from 50 to 40. The Reviewer moved to 55 for correct rejection and 40 for incorrect approval. The next discovery selected the eligible 50-point alternative.

Use any actual runner failure in the recording as a finding. The archived cards remain historical evidence.

## 2:55–3:40 · Human control, limitations, and AI use

1. Return to **Live Run**, choose **Case B**, and click **Start workflow**. Immediately click **Emergency stop**, enter “Demo operator stop” in the audit reason, and confirm. Show the stopped banner, epoch and listed cancellation if the stop won the race. If work finished first, describe the observed order and show the disabled start control.
2. Click **Resume network**, enter “Demo operator resume,” and confirm. Show that the network accepts fresh work while any cancelled run stays terminal.
3. Say: “This is a local prototype. The demo used deterministic agents and made-up data. Synthetic owners can still collude. AI helped implement the scaffold, tests and dashboard. We corrected an early invalid type annotation and a clipped graph found in browser testing. The optional self-healing path was deferred.”
