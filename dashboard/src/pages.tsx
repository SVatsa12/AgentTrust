import { useCallback, useMemo, useState, type FormEvent } from 'react'
import { ChevronDown, CircleCheck, Fingerprint,
  Play, ShieldAlert, ShieldCheck, ShieldOff, Terminal, Users } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { Agent, Api, Artifact, Decision, Event, History, Rating, Receipt, Report, Run, Snapshot, UserProfile } from './api'
import { useResource } from './hooks'
import { ActivityList, AgentIdentity, Empty, Identicon, Panel, RunRows, Status, Topology, cut, nameFor, roleName, severity, when, words, type Confirmation } from './components'
import { Pipeline, RecoveryTimeline, ValidationGate } from './verification'

type Common = { data: Snapshot; events: Event[]; client: Api; stale: boolean; refresh: () => void; confirm: (item: Confirmation) => void; user: UserProfile }
const noRun = (runs: Run[]) => runs.find(run => run.status === 'running') ?? runs.find(run => run.stages.some(stage => stage.requester_id))

function Feedback({ ratings, agents }: { ratings: Rating[] | null; agents: Agent[] }) {
  if (!ratings) return <p className="quiet">Loading social feedback…</p>
  if (!ratings.length) return <p className="quiet">No accepted feedback.</p>
  return <ul className="clean-list">{ratings.map(r => <li key={r.stage_id + r.rater_id}>
    <strong>{r.score}/5 · {nameFor(agents, r.rater_id)}</strong><small>{when(r.created_at)}</small>
    {r.note && <p>{r.note}</p>}</li>)}</ul>
}

const receiptReasons: Record<string, string> = {
  VALID_RESEARCH: 'Independently validated research',
  VALID_REVIEW: 'Independently validated review',
  VALID_FINAL: 'Independently validated final report',
  INVALID_RESEARCH: 'Independent validation rejected the research',
  INVALID_REVIEW: 'Independent validation rejected the review',
  INVALID_FINAL: 'Independent validation rejected the final report',
  REWARD_ALREADY_EARNED: 'Reward already earned',
}

function ReputationReceipts({ receipts, agents }: { receipts: Receipt[]; agents: Agent[] }) {
  if (!receipts.length) return <Empty title="No recorded reputation outcomes" />
  return <div className="disclosure-list reputation-receipts">{receipts.map(receipt => {
    const agent = agents.find(item => item.agent_id === receipt.agent_id)
    const change = receipt.old_score === null || receipt.new_score === null ? 'No reputation change'
      : `${receipt.old_score} → ${receipt.new_score} (${receipt.applied_delta >= 0 ? '+' : ''}${receipt.applied_delta})`
    return <details key={receipt.id}><summary>
      <div>{agent ? <AgentIdentity agent={agent} /> : <strong>{receipt.agent_id}</strong>}
        <small>Reason: {receiptReasons[receipt.reason] ?? words(receipt.reason)}</small>
        <small>Workflow {cut(receipt.run_id)} · {when(receipt.created_at)}</small>
      </div><strong className="receipt-change">{change}</strong><ChevronDown size={16} />
    </summary>
      <dl className="key-values receipt-references">
        <dt>Workflow</dt><dd className="mono">{receipt.run_id ?? 'Unavailable'}</dd>
        <dt>Stage</dt><dd className="mono">{receipt.stage_id ?? 'Unavailable'}</dd>
      </dl>
      {Object.keys(receipt.evidence).length ? <pre aria-label="Supporting evidence">{JSON.stringify(receipt.evidence, null, 2)}</pre>
        : <p className="quiet receipt-references">No supporting evidence recorded.</p>}
    </details>
  })}</div>
}

export function AgentNetwork({ data, client, stale, confirm, user, selected, setSelected }: Common & {
  selected?: string; setSelected: (id: string) => void
}) {
  const agent = data.agents.find(a => a.agent_id === selected) ?? data.agents[0]
  const agentId = agent?.agent_id
  const load = useCallback((signal: AbortSignal) => Promise.all([
    client.history(agentId!, signal), client.ratings(agentId!, signal), client.receipts({ agent_id: agentId! }, signal),
  ]), [client, agentId])
  const resource = useResource(agentId ? load : null)
  const [runId, setRunId] = useState('')
  const run = data.runs.find(row => row.id === runId) ?? noRun(data.runs)
  return <div className="split-grid">
    <div className="stack"><Panel title="Collaboration graph" label="Select an agent to inspect its identity and permissions."
      action={data.runs.length > 0 && <select aria-label="Graph workflow" value={run?.id ?? ''} onChange={e => setRunId(e.target.value)}>
        <option value="" disabled>Choose a workflow</option>{data.runs.map(r => <option value={r.id} key={r.id}>{words(r.case_id)} · {cut(r.id)}</option>)}</select>}>
      <Topology agents={data.agents} run={run} selected={agentId} onSelect={setSelected} tall />
    </Panel>
    <Panel title="Agent directory"><div className="table-scroll"><table><thead><tr><th>Agent and owner</th><th>Trust</th><th>Validated</th><th>Rejected</th><th>Availability</th></tr></thead><tbody>
      {[...data.agents].sort((a,b) => b.trust_score-a.trust_score || a.name.localeCompare(b.name)).map(a => <tr key={a.agent_id}><td><button className="text-link" onClick={() => setSelected(a.agent_id)}><AgentIdentity agent={a} /></button></td><td>{a.trust_score}</td><td>{a.validated_work}</td><td>{a.rejected_work}</td>
      <td><Status value={a.status === 'suspended' ? 'suspended' : data.network.status === 'stopped' ? 'stopped' : a.available ? 'available' : a.online ? 'busy' : 'offline'} /></td></tr>)}
    </tbody></table></div>{!data.agents.length && <Empty title="No agents enrolled" />}</Panel></div>
    <Panel title="Agent inspector" action={<Fingerprint size={20} className="dim" />}>
      {agent ? <div className="panel-body stack">
        <div className="profile-title"><Identicon fingerprint={agent.fingerprint} /><div><h3>{agent.name}</h3><p>{agent.owner_display_name}</p></div><Status value={agent.status} /></div>
        <div className="profile-score">
          <div><small>Current verified reputation</small><strong>{agent.trust_score}<span> / 100</span></strong></div>
          <div><small>Total validated tasks</small><strong>{agent.validated_work}</strong></div>
          <div><small>Reward-eligible completed work</small><strong>{agent.reward_eligible_work}</strong></div>
          <div><small>Duplicate rewards prevented</small><strong>{agent.duplicate_rewards_prevented}</strong></div>
        </div>
        <p className="quiet">Repeated work can pass validation. The same owner, role, and case can earn a reputation reward once.</p>
        <dl className="key-values"><dt>Agent ID</dt><dd className="mono">{cut(agent.agent_id)}…</dd>
          <dt>Registered role</dt><dd>{agent.role ? roleName(agent.role) : 'Custom policy'}</dd>
          <dt>Last heartbeat</dt><dd>{when(agent.last_seen)}</dd>
          <dt>Owner ID</dt><dd className="mono">{agent.owner_id}</dd><dt>Connection</dt><dd><Status value={agent.online ? 'online' : 'offline'} /></dd></dl>
        <details className="fingerprint-detail"><summary>Public-key fingerprint</summary>
          <p className="mono">{agent.fingerprint}</p>
          <p className="quiet">The shortened agent ID is the prefix of this SHA-256 fingerprint. The glyph is a visual aid. Authentication verifies signatures using the Ed25519 public key.</p>
        </details>
        <div><h4>Capabilities</h4><div className="chips">{agent.capabilities.map(x => <span key={x}>{words(x)}</span>)}</div></div>
        <div><h4>Permissions</h4><div className="chips">{agent.permissions.map(x => <span key={x}>{words(x)}</span>)}</div></div>
        {user.can_control_demo && <button className={`button ${agent.status === 'active' ? 'danger' : 'secondary'}`} disabled={stale || data.network.status === 'stopped'}
          onClick={() => confirm({ title: agent.status === 'active' ? `Suspend ${agent.name}?` : `Restore ${agent.name}?`,
            description: agent.status === 'active' ? 'This will cancel active workflows affected by this agent.' : 'The agent can accept fresh work after a new heartbeat.',
            action: agent.status === 'active' ? 'Suspend agent' : 'Restore agent', danger: agent.status === 'active',
            path: `/agents/${encodeURIComponent(agent.agent_id)}/${agent.status === 'active' ? 'suspend' : 'restore'}` })}>
          {agent.status === 'active' ? <ShieldOff size={16} /> : <ShieldCheck size={16} />}
          {agent.status === 'active' ? 'Suspend agent' : 'Restore agent'}</button>}
        {resource.error && <p role="alert" className="error-text">{resource.error}</p>}
        <div><h4>Verified work history</h4>
          <p className="quiet">{agent.validated_work} verified · {agent.rejected_work} rejected · {agent.reward_eligible_work} reward-eligible</p>
          {resource.value && <><TrustChart history={resource.value[0]} /><ReputationReceipts receipts={resource.value[2]} agents={data.agents} /></>}</div>
        <div><h4>Recent assignments</h4>
          <ul className="clean-list">{data.runs.flatMap(workflow => workflow.stages
            .filter(stage => stage.assignee_id === agent.agent_id)
            .map(stage => <li key={stage.id}><strong>{words(workflow.case_id)} · {roleName(stage.role)} attempt {stage.attempt}</strong>
              <small>Workflow {cut(workflow.id)} · Assignment {cut(stage.id)}</small>
              <Status value={stage.status} /></li>)).slice(0, 8)}</ul>
        </div>
        <div><h4>Social feedback</h4><p className="quiet">Peer feedback has zero impact on verified reputation.</p><Feedback ratings={resource.value?.[1] ?? null} agents={data.agents} /></div>
      </div> : <Empty icon="network" title="Select a registered agent" />}
    </Panel>
  </div>
}

const toolStyle = { background: '#ffffff', border: '1px solid #d8d9d0', borderRadius: 8, color: '#17221b' }
const axis = { fill: '#586258', fontSize: 11 }
function VerifiedReport({ report, artifacts }: { report: Report; artifacts: Artifact[] }) {
  const reviewer = artifacts.find(artifact => artifact.id === report.summary.review_artifact_id && artifact.status === 'validated')
  const verdict = reviewer?.payload.verdict
  const chart = report.rows.map(row => ({ company: words(row.company_id), factor: Number(row.capacity_factor_pct) }))
  return <Panel title="Verified final report" label={`${words(report.case_id)} · capacity factor`} action={<Status value="validated" label="Verified" />}>
    <div className="panel-body report-summary"><ShieldCheck size={22} /><div><strong>{words(report.summary.top_company_id)} ranks first at {report.summary.capacity_factor_pct}%.</strong>
      <p>Independent validation passed · Reviewer verdict: {typeof verdict === 'string' ? words(verdict) : 'Unavailable'}</p></div></div>
    <div className="chart report-chart"><ResponsiveContainer width="100%" height={223}><BarChart data={chart} layout="vertical" margin={{ left: 8, right: 26 }}>
      <CartesianGrid stroke="#d8d9d0" horizontal={false} strokeDasharray="3 5" /><XAxis type="number" domain={[0, 100]} unit="%" tick={axis} axisLine={false} tickLine={false} />
      <YAxis type="category" dataKey="company" width={74} tick={axis} axisLine={false} tickLine={false} /><Tooltip contentStyle={toolStyle} cursor={{fill:'#edf2e9'}} formatter={value => [`${value}%`, 'Capacity factor']} />
      <Bar dataKey="factor" fill="#52745a" radius={[0, 4, 4, 0]} barSize={17} isAnimationActive={false} /></BarChart></ResponsiveContainer></div>
    <div className="table-scroll"><table><thead><tr><th>Rank</th><th>Company</th><th>Factor</th><th>Capacity</th><th>Generation</th><th>Source</th></tr></thead><tbody>
      {report.rows.map((row, i) => <tr key={row.company_id}><td>{i + 1}</td><td>{words(row.company_id)}</td><td>{row.capacity_factor_pct}%</td>
        <td>{row.capacity_mw.toLocaleString()} MW</td><td>{row.energy_mwh.toLocaleString()} MWh</td><td className="mono">{row.source_id}</td></tr>)}
    </tbody></table></div>
  </Panel>
}
function Decisions({ decisions, agents }: { decisions: Decision[]; agents: Agent[] }) {
  if (!decisions.length) return <Empty title="No discovery decisions yet" />
  return <div className="disclosure-list">
    <p className="quiet">The assigned Planner requests partner discovery. The server applies eligibility and ranking rules.</p>
    {[...decisions].reverse().map(item => <details key={item.id}>
    <summary><div><strong>{roleName(item.role)} · {words(item.capability)}</strong>
      <small>{item.stage_id ? 'Assignment decision' : 'Discovery preview'} · {words(item.reason)}</small></div><ChevronDown size={16} /></summary>
    <dl className="key-values receipt-references">
      <dt>Discovery requester</dt><dd>{item.requester_type === 'agent' && item.requester_id ? nameFor(agents, item.requester_id) : item.requester_type ? words(item.requester_type) : 'Unavailable'}</dd>
      <dt>Selected candidate</dt><dd>{item.chosen_id ? nameFor(agents, item.chosen_id) : 'No eligible candidate'}</dd>
      {item.discovery_event_id !== null && <><dt>Discovery event</dt><dd>#{item.discovery_event_id}</dd></>}
    </dl>
    <div className="table-scroll candidate-list"><table>
      <caption>Candidate snapshot · {when(item.created_at)}</caption>
      <thead><tr><th>Rank</th><th>Agent</th><th>Required capability</th><th>Reputation at selection</th><th>Eligibility</th><th>Decision reason</th></tr></thead>
      <tbody>{item.candidates.map((candidate, index) => {
        const agent = agents.find(entry => entry.agent_id === candidate.agent_id)
        const selected = candidate.agent_id === item.chosen_id
        const winner = item.candidates.find(entry => entry.agent_id === item.chosen_id)
        return <tr key={candidate.agent_id}><td>{candidate.eligible ? item.candidates.slice(0, index + 1).filter(entry => entry.eligible).length : '—'}</td>
          <td>{agent ? <AgentIdentity agent={agent} /> : <span className="mono">{candidate.agent_id}</span>}</td>
          <td>{words(item.capability)}</td><td>{candidate.trust_score}</td>
          <td><Status value={selected ? 'validated' : candidate.eligible ? 'available' : 'rejected'}
            label={selected ? 'Selected' : candidate.eligible ? 'Eligible alternative' : 'Excluded'} /></td>
          <td>{selected ? (item.reason === 'HIGHEST_TRUST_STABLE_ID' ? 'Highest eligible reputation, then stable agent ID' : words(item.reason))
            : candidate.eligible ? (candidate.trust_score === winner?.trust_score
              ? 'Tied on reputation. Stable agent ID broke the tie.' : 'Lower reputation than the selected candidate')
              : candidate.reasons.map(words).join(' · ')}</td></tr>
      })}</tbody>
    </table></div>
    </details>)}</div>
}

export function Workflows({ data, events, client, stale, refresh, confirm, user, selected, setSelected }: Common & {
  selected?: string; setSelected: (id: string) => void
}) {
  const snapshotRun = data.runs.find(r => r.id === selected) ?? (!selected ? data.runs[0] : undefined)
  const runId = snapshotRun?.id
  const [caseId, setCaseId] = useState('')
  const [starting, setStarting] = useState(false)
  const [failure, setFailure] = useState('')
  const load = useCallback((signal: AbortSignal) => Promise.all([
    client.detail(runId!, signal), client.decisions(runId!, signal), client.artifacts(runId!, signal),
    client.receipts({ run_id: runId! }, signal),
  ]), [client, runId])
  const detail = useResource(runId ? load : null)
  const result = detail.value?.[0].id === runId ? detail.value : null
  const confirmed = result?.[0]
  const stageMap = new Map(snapshotRun?.stages.map(stage => [stage.id, stage]) ?? [])
  for (const stage of confirmed?.stages ?? []) {
    const known = stageMap.get(stage.id)
    if (!known || stage.version > known.version) stageMap.set(stage.id, { ...known, ...stage })
  }
  const run = snapshotRun && confirmed ? {
    ...snapshotRun,
    status: ['created', 'running'].includes(snapshotRun.status) && !['created', 'running'].includes(confirmed.status)
      ? confirmed.status : snapshotRun.status,
    stages: [...stageMap.values()],
  } : snapshotRun
  const option = data.cases.find(item => item.case_id === caseId) ?? data.cases[0]
  const planners = data.agents.filter(agent => agent.capabilities.includes('plan') &&
    ['accept', 'read_assigned', 'submit', 'discover', 'delegate'].every(permission => agent.permissions.includes(permission)))
  const activePlanners = planners.filter(agent => agent.status === 'active')
  const qualifiedPlanners = activePlanners.filter(agent => agent.trust_score >= data.minimum_discovery_trust)
  const startBlocked = starting ? 'Submitting workflow request…'
    : stale ? 'Waiting for a current backend snapshot.'
    : data.network.status === 'stopped' ? 'Network stopped. Resume the network to start work.'
    : !option ? 'No synthetic case is available.'
    : !planners.length ? 'No Planner with the required permissions is registered.'
    : !activePlanners.length ? 'All qualified Planner identities are suspended.'
    : !qualifiedPlanners.length ? `No active Planner meets the minimum reputation of ${data.minimum_discovery_trust}.`
    : !qualifiedPlanners.some(agent => agent.online) ? 'Waiting for a Planner heartbeat.'
    : !qualifiedPlanners.some(agent => agent.available) ? 'Eligible Planners are busy.'
    : ''
  const report = run?.status === 'completed' && result?.[0].status === 'completed' ? result[0].report : null
  const quarantined = result?.[2].filter(artifact => artifact.status !== 'validated') ?? []
  async function start(e: FormEvent) {
    e.preventDefault()
    if (!option || startBlocked) return
    setStarting(true); setFailure('')
    try {
      const created = await client.start(option)
      setSelected(created.id)
      refresh()
    } catch (e) { setFailure(e instanceof Error ? e.message : 'Workflow request failed.') }
    finally { setStarting(false) }
  }
  return <div className="stack">
    <section className="launch-surface panel">
      <div className="launch-objective"><h2>Research objective</h2><p>Rank synthetic renewable-energy companies by capacity factor.</p></div>
      <form className="launch-form" onSubmit={start}><label>Synthetic case for the next workflow<select value={option?.case_id ?? ''} onChange={e => setCaseId(e.target.value)}>
        {data.cases.map(c => <option value={c.case_id} key={c.case_id}>{words(c.case_id)} · dataset {c.dataset_version}</option>)}</select></label>
        <button className="button primary" disabled={Boolean(startBlocked)} aria-describedby={startBlocked ? 'start-disabled-reason' : undefined}><Play size={15} />{starting ? 'Starting…' : 'Start workflow'}</button>
        {startBlocked && <span id="start-disabled-reason" className="dim">{startBlocked}</span>}
        {failure && <span role="alert" className="error-text">{failure}</span>}</form>
    </section>
    {run && <div className="run-strip"><div><strong>Inspecting workflow · {words(run.case_id)}</strong><span className="mono">{cut(run.id)}</span></div>
        <span>Started {when(run.created_at)} · workflow epoch {run.epoch}</span><Status value={run.status} />
          {['running', 'created'].includes(run.status) && (user.can_control_demo || (Boolean(user.id) && run.owner_user_id === user.id)) &&
            <button className="button danger" disabled={stale || data.network.status === 'stopped'}
              onClick={() => confirm({ title: 'Cancel workflow?', description: `Unfinished stages for ${words(run.case_id)} will be cancelled. Committed results stay in history.`,
                action: 'Cancel workflow', path: `/runs/${encodeURIComponent(run.id)}/cancel`, danger: true })}>Cancel workflow</button>}
        {run.completed_at && <span>Closed {when(run.completed_at)}</span>}</div>}
    {!run && selected && <p className="quiet" role="status">Waiting for the selected run’s snapshot.</p>}
    <Pipeline key={runId} run={run} detail={confirmed} agents={data.agents} artifacts={result?.[2] ?? []}
      events={events} decisions={result?.[1] ?? []} discovery={<Decisions decisions={result?.[1] ?? []} agents={data.agents} />} />
    {confirmed && result && <RecoveryTimeline detail={confirmed} agents={data.agents} decisions={result[1]} />}
    <ValidationGate run={run} detail={confirmed} agents={data.agents} events={events} artifacts={result?.[2] ?? []} />
      {detail.error && <p className="error-text" role="alert">{detail.error}</p>}
      {report && <VerifiedReport report={report} artifacts={result?.[2] ?? []} />}
      {result && <Panel title="Reputation outcomes"><ReputationReceipts receipts={result[3]} agents={data.agents} /></Panel>}
      {quarantined.length > 0 && <Panel title="Quarantined artifacts" label="Unverified work · excluded from the final report" action={<ShieldAlert className="amber" size={19} />}>
        <div className="disclosure-list">{quarantined.map(item => <details key={item.id}>
          <summary><div><strong>{roleName(item.role)} · {cut(item.id)}</strong><small>{words(item.status)} · SHA-256 {cut(item.sha256)}</small></div><ChevronDown size={16} /></summary>
          <pre>{JSON.stringify(item.payload, null, 2)}</pre></details>)}</div></Panel>}
    <Panel title="Workflow history" label="Select a run to inspect its recorded evidence.">
      <RunRows runs={data.runs.map(item => item.id === run?.id ? run : item)} onSelect={setSelected} /></Panel>
  </div>
}

function TrustChart({ history }: { history: History[] }) {
  if (!history.length) return <Empty title="No recorded score changes">The chart starts when verified work changes this agent’s score.</Empty>
  const first = history[0]
  const data = [{ label: 'Before first event', score: first.old_score }, ...history.map(h => ({ label: when(h.created_at), score: h.new_score }))]
  return <div className="chart"><ResponsiveContainer width="100%" height={235}><LineChart data={data} margin={{top: 12, right: 20, left: 0, bottom: 6}}>
    <CartesianGrid vertical={false} stroke="#d8d9d0" strokeDasharray="3 5" /><XAxis dataKey="label" tick={axis} axisLine={false} tickLine={false} minTickGap={30} />
    <YAxis domain={[0, 100]} tick={axis} axisLine={false} tickLine={false} width={36} /><Tooltip contentStyle={toolStyle} />
    <Line type="linear" dataKey="score" name="Verified reputation" stroke="#52745a" strokeWidth={3} dot={{r: 4, fill: '#52745a'}} activeDot={{r: 6}} isAnimationActive={false} />
  </LineChart></ResponsiveContainer></div>
}
export function SecurityCenter({ data, events, client }: Common) {
  const [kind, setKind] = useState('')
  const [level, setLevel] = useState('')
  const [actor, setActor] = useState('')
  const [runId, setRunId] = useState('')
  const [selected, setSelected] = useState<number>()
  const evidence = useResource(client.defenseEvidence, 60000)
  const kinds = useMemo(() => [...new Set(events.map(e => e.kind))].sort(), [events])
  const visible = [...events].reverse().filter(e => (!kind || e.kind === kind) && (!level || severity(e) === level)
    && (!actor || e.actor_id === actor || e.target_id === actor || e.detail.agent_id === actor || e.detail.ratee_id === actor)
    && (!runId || e.run_id === runId))
  const event = events.find(e => e.id === selected)
  const eventRun = event?.run_id ? data.runs.find(run => run.id === event.run_id) : undefined
  const eventWorkflowStatus = typeof event?.detail.status === 'string' && event.run_id ? event.detail.status
    : event?.detail.code === 'RUN_CANCELLED' ? 'cancelled' : undefined
  return <div className="stack"><section className="archive-label" aria-labelledby="recorded-verification">
    <ShieldCheck size={22} aria-hidden="true" />
    <div><h2 id="recorded-verification">Recorded Security Verification</h2>
      <p>These results were obtained from independently reproducible security scenarios using HTTPX ASGITransport and isolated SQLite databases. Reputation values reflect the test environment, not the current live network.</p></div>
  </section><div className="attack-lanes">
    {[{ name: 'Impersonation', icon: Fingerprint, note: 'Identity binding and challenge replay' },
      { name: 'Fake reviews', icon: Users, note: 'Feedback eligibility and duplicate ratings' },
      { name: 'Bad work', icon: ShieldAlert, note: 'Artifact integrity and independent validation' }].map((item, index) => {
        const scenario = evidence.value?.scenarios.find(record => record.name === item.name)
        const badWork = item.name === 'Bad work'
        const attackChecks = scenario?.checks.filter(check => !check.legitimate_control)
        const commands = ['impersonation', 'fake_reviews', 'bad_work']
        return <section className="panel attack-lane" key={item.name}>
          <div className="lane-header"><span className="metric-icon blue"><item.icon size={19} /></span><div><h2>{item.name}</h2><p>{item.note}</p></div>
            <Status value={scenario?.assertions_passed === true ? 'validated' : scenario?.assertions_passed === false ? 'rejected' : 'pending'}
              label={scenario?.assertions_passed === true ? 'Defense passed' : scenario?.assertions_passed === false ? 'Defense failed' : scenario || evidence.error ? 'Not recorded' : 'Loading'} /></div>
          {badWork ? <div className="panel-body stack">
            <p className="quiet">Scenarios A and B use separate isolated test states. Each starts with its own fixture agents and reputation baseline.</p>
            <div className="split-grid">{evidence.value?.invalid_work?.map(record => <section className="recorded-case" key={record.scenario}>
              <h3>{record.scenario === 'A' ? 'Scenario A: Incorrect research with correct Reviewer rejection'
                : 'Scenario B: Incorrect research with incorrect Reviewer approval'}</h3>
              <p><b>HTTP {record.intake_status} — Artifact received</b></p>
              {!record.report_published && <strong className="publication-blocked"><ShieldAlert size={15} aria-hidden="true" />Publication blocked</strong>}
              <p>Independent validation rejected the incorrect research.</p>
              <p>Researcher reputation: <b>{record.researcher_before} → {record.researcher_after}</b></p>
              <p>Reviewer reputation: <b>{record.reviewer_before} → {record.reviewer_after}</b></p>
              <p><b>Recorded discovery selection</b><br />
                Before: {words(record.researcher)} at {record.researcher_before}. After: {words(record.alternate)} at {record.alternate_score}.</p>
            </section>)}</div>
          </div> : <><div className="lane-columns"><div><h3>{item.name === 'Fake reviews' ? 'Fake-review attempts' : 'Attack action'}</h3><ul>{attackChecks?.map(check => <li key={check.action}>{check.action}</li>) ?? <li>No recorded actions.</li>}</ul></div>
          <div><h3>Network response</h3><ul>{attackChecks?.map(check => <li key={check.action}><b>{check.response}</b><span>{check.outcome}</span></li>) ?? <li>No recorded responses.</li>}</ul></div>
          <div><h3>Reputation outcome</h3><ul>{scenario?.reputation?.map(score => <li key={score.subject}><strong className={`score-change ${score.after < score.before ? 'red' : 'green'}`}>{score.before} → {score.after}</strong><span>{score.subject}</span></li>) ?? <li>Not recorded</li>}</ul>
            {item.name === 'Impersonation' && <p className="quiet">Anonymous actor · reputation not recorded</p>}</div></div>
          {scenario?.checks.filter(check => check.legitimate_control).map(check => <section className="panel-body recorded-control" key={check.action}>
            <h3>Legitimate feedback control</h3><p>{check.action}</p><p><b>{check.response}</b> · {check.outcome}</p>
          </section>)}</>}
          <div className="lane-footer"><p>{scenario?.limitation ?? evidence.error ?? 'Awaiting archived evidence.'}</p><code>python -m attacks.{commands[index]}</code></div>
        </section>
      })}
  </div>{evidence.value?.recovery?.length ? <Panel title="Recorded autonomous recovery verification" label="Independent worker processes on an isolated loopback runtime with temporary identities and SQLite.">
    <div className="panel-body">{evidence.value.recovery.map(item => <section className="recorded-case" key={item.workflow_id}>
      <h3>{item.label}</h3>
      <p>Workflow <code>{item.workflow_id}</code> · <Status value={item.outcome} label={item.published ? 'Recovered and verified' : undefined} /></p>
      <p>Original assignment <code>{item.first_assignment}</code></p>
      <p>Replacement assignment <code>{item.replacement_assignment}</code> · Selection event #{item.discovery_event_id}</p>
      {item.stale_status !== null && <p>Authenticated late submission · HTTP {item.stale_status}</p>}
    </section>)}</div>
  </Panel> : null}{evidence.value?.controls?.length ? <Panel title="Recorded human-control verification" label="Separate isolated cancellation fixtures. Event IDs are local to each fixture.">
    <div className="panel-body split-grid">{evidence.value.controls.map(record => <section className="recorded-case" key={record.label}>
      <h3>{record.label}</h3>
      <p>Event #{record.event_id}{record.cancellation_event_id !== undefined && <> · Workflow cancellation event #{record.cancellation_event_id}</>}</p>
      <p><Status value={record.workflow_status} /> · Workflow epoch {record.workflow_epoch}
        {record.network_epoch !== undefined && <> · Network epoch {record.network_epoch}</>}</p>
      {record.late_submission_status !== undefined && <p><b>Late submission rejected · HTTP {record.late_submission_status}</b> (observed API response)</p>}
    </section>)}</div>
  </Panel> : null}<div className="split-grid"><Panel title="Live security events" label="Current network audit · newest first" action={<Terminal size={18} className="dim" />}>
    <div className="filters"><label>Type<select value={kind} onChange={e => setKind(e.target.value)}><option value="">All types</option>{kinds.map(k => <option key={k} value={k}>{words(k)}</option>)}</select></label>
      <label>Severity<select value={level} onChange={e => setLevel(e.target.value)}><option value="">All levels</option>{['warning','success','info'].map(l => <option key={l} value={l}>{words(l)}</option>)}</select></label>
      <label>Agent<select value={actor} onChange={e => setActor(e.target.value)}><option value="">All agents</option>{data.agents.map(a => <option key={a.agent_id} value={a.agent_id}>{a.name}</option>)}</select></label>
      <label>Workflow<select value={runId} onChange={e => setRunId(e.target.value)}><option value="">All workflows</option>{data.runs.map(r => <option key={r.id} value={r.id}>{words(r.case_id)} · {cut(r.id)}</option>)}</select></label></div>
    <ActivityList events={visible} agents={data.agents} onInspect={item => setSelected(item.id)} />
  </Panel><Panel title="Event inspector" action={<CircleCheck size={18} className="dim" />}>
    {event ? <div className="panel-body stack"><h3>Event #{event.id}</h3><dl className="key-values">
      <dt>Type</dt><dd>{words(event.kind)}</dd><dt>Severity</dt><dd>{words(severity(event))}</dd><dt>Actor</dt><dd>{event.actor_id ? nameFor(data.agents, event.actor_id) : words(event.actor_type)}</dd>
      <dt>Workflow</dt><dd className="mono">{event.run_id ?? '—'}</dd><dt>Timestamp</dt><dd>{when(event.created_at)}</dd></dl>
      <dl className="key-values">
        {eventWorkflowStatus && <><dt>Recorded workflow status</dt><dd><Status value={eventWorkflowStatus} /></dd></>}
        {eventRun && <><dt>Workflow epoch</dt><dd>{eventRun.epoch}</dd></>}
        {typeof event.detail.epoch === 'number' && <><dt>Recorded network epoch</dt><dd>{event.detail.epoch}</dd></>}
      </dl>
      <pre>{JSON.stringify(event.detail, null, 2)}</pre></div> : <Empty title="Select an audit event">View its actor, workflow and recorded details.</Empty>}
  </Panel></div></div>
}
