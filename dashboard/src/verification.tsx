import { useState, type ReactNode } from 'react'
import { ArrowRight, Check, ChevronDown, CircleMinus, Clock3, FileCheck2, Fingerprint, GitBranch, Search, ShieldCheck, ShieldX, X } from 'lucide-react'
import type { Agent, Artifact, Decision, Event, Run, RunDetail } from './api'
import { AgentIdentity, Panel, Status, cut, nameFor, roleName, when, words } from './components'

const groups = [
  { label: 'Company completeness', role: 'research', fields: ['case_id', 'presence', 'duplicates', 'known'] },
  { label: 'Numerical accuracy', role: 'research', fields: ['capacity_mw', 'energy_mwh', 'hours'] },
  { label: 'Source citations', role: 'research', fields: ['source_id'] },
  { label: 'Capacity-factor calculation', role: 'research', fields: ['capacity_factor_pct'] },
  { label: 'Ranking correctness', role: 'research', fields: ['ranking'] },
  { label: 'Artifact integrity', role: 'research', fields: ['integrity'] },
  { label: 'Independent review checks', role: 'review', fields: ['verdict', 'coverage', 'reference'] },
  { label: 'Final report validation', role: 'planner', fields: ['references', 'canonical', 'summary'] },
] as const

function latestStage(run: Run | undefined, role: Run['stages'][number]['role']) {
  return run?.stages.filter(stage => stage.role === role).sort((a, b) => b.attempt - a.attempt)[0]
}

function gateState(run: Run, detail: RunDetail | undefined) {
  if (run.status === 'cancelled') return 'cancelled'
  if ((['planner', 'research', 'review'] as const).some(role => latestStage(run, role)?.status === 'rejected')) return 'blocked'
  if (run.status === 'completed' && detail?.report) return 'verified'
  if (run.status === 'failed') return 'closed'
  return 'pending'
}

export function ValidationGate({ run, detail, agents, events, artifacts }: {
  run: Run | undefined; detail?: RunDetail; agents: Agent[]; events: Event[]; artifacts: Artifact[]
}) {
  const state = run ? gateState(run, detail) : 'pending'
  const blocked = state === 'blocked'
  const heading = { verified: 'Evidence verified', blocked: 'Publication blocked', cancelled: 'Run cancelled',
    closed: 'Run closed', pending: 'Awaiting verification' }[state]
  const groupChecks = groups.map(group => {
    const stage = latestStage(run, group.role)
    const validation = detail?.validations.find(item => item.stage_id === stage?.id)
    const matches = validation?.checks.filter(check => (group.fields as readonly string[]).includes(check.field)) ?? []
    const complete = group.fields.every(field => matches.some(check => check.field === field))
    const active = run?.status === 'running' || run?.status === 'created'
    const status = matches.some(check => !check.passed) ? 'FAIL' : complete ? 'PASS'
      : active && !validation ? 'PENDING' : 'NOT RECORDED'
    return { ...group, matches, status }
  })
  const rejected = detail?.validations.find(item => !item.passed)
  const stage = run?.stages.find(item => item.id === rejected?.stage_id)
  const penalty = [...events].reverse().find(event => event.run_id === run?.id && event.target_id === stage?.id && event.detail.code === 'TRUST_DECREASED')
  const change = penalty?.detail
  const review = artifacts.find(artifact => artifact.stage_id === latestStage(run, 'review')?.id)
  const verdict = review?.payload.verdict
  return <section className={`validation-gate ${state}`} aria-labelledby="validation-heading">
    <div className="gate-heading"><div className="gate-icon">{blocked ? <ShieldX size={29} /> : <ShieldCheck size={29} />}</div>
      <div><div className="gate-eyebrow">SERVER-SIDE EVIDENCE</div><h2 id="validation-heading">Independent validation</h2></div>
      <span className="gate-status"><i />{heading}</span>
    </div>
    <div className="gate-body">
      {(blocked || state === 'cancelled' || state === 'closed') && <div className="gate-message">
        <strong>Report not published</strong>
        {stage && <span>{nameFor(agents, stage.assignee_id)} · rejected artifact {cut(rejected?.artifact_id)}</span>}
        {detail?.reason && <code>{detail.reason}</code>}
        {rejected && [...new Set(rejected.checks.filter(check => !check.passed).map(check => check.reason))]
          .map(reason => <code key={reason}>{reason}</code>)}
        {change && typeof change.old_score === 'number' && typeof change.new_score === 'number' && <span>Recorded trust: {change.old_score} → {change.new_score}</span>}
      </div>}
      <div className="evidence-grid">{groupChecks.map(group => {
        const Icon = group.status === 'PASS' ? Check : group.status === 'FAIL' ? X : group.status === 'PENDING' ? Clock3 : CircleMinus
        const tone = group.status.toLowerCase().replaceAll(' ', '-')
        const failed = group.matches.filter(check => !check.passed)
        return <details key={group.label} className={`check-cell ${tone}`}>
          <summary><span className="check-icon"><Icon size={15} /></span><strong>{group.label}</strong>
            <span className="check-result">{group.status}</span><ChevronDown className="check-chevron" size={13} /></summary>
          {failed.length > 0 && <div className="reason-codes">{[...new Set(failed.map(check => check.reason))].map(reason => <code key={reason}>{reason}</code>)}</div>}
          <div className="check-detail">{group.matches.length ? group.matches.map((check, index) => <p key={index}>
            <span>{check.company_id === '_' ? 'Artifact' : words(check.company_id)} · {words(check.field)}</span>
            <code>{check.passed ? 'PASS' : check.reason}</code></p>) : <p>No recorded check details.</p>}</div>
          {group.role === 'review' && typeof verdict === 'string' && <p className="check-detail">Recorded Reviewer verdict · <strong>{words(verdict)}</strong></p>}
        </details>
      })}</div>
    </div>
  </section>
}

type Step = { title: string; status: string; owner: ReactNode; stamp?: string; reference?: string; icon: typeof GitBranch; body: ReactNode }

export function Pipeline({ run, detail, agents, artifacts, events, decisions, discovery }: {
  run: Run | undefined; detail?: RunDetail; agents: Agent[]; artifacts: Artifact[]; events: Event[];
  decisions: Decision[]; discovery: ReactNode;
}) {
  const [selected, setSelected] = useState<number | null>(null)
  const observed = events.filter(event => event.run_id === run?.id)
  const identity = (id?: string | null) => {
    const agent = agents.find(item => item.agent_id === id)
    return agent ? <AgentIdentity agent={agent} /> : id ? cut(id) : 'Awaiting assignment'
  }
  const make = (title: string, role: Run['stages'][number]['role'], icon: typeof GitBranch, kind?: string): Step => {
    const stage = latestStage(run, role)
    const artifact = kind === 'STAGE_ACCEPTED' ? undefined : artifacts.find(item => item.stage_id === stage?.id)
    const entry = [...observed].reverse().find(event => event.target_id === stage?.id && (kind
      ? event.detail.code === kind
      : ['STAGE_OFFERED', 'STAGE_ACCEPTED', 'ARTIFACT_SUBMITTED', 'VALIDATION_PASSED', 'VALIDATION_FAILED', 'STAGE_CANCELLED', 'STAGE_EXPIRED', 'STAGE_TIMED_OUT'].includes(String(event.detail.code))))
    const execution = observed.find(event => event.target_id === stage?.id && event.detail.code === 'STEP_EXECUTED')
    const inferenceStart = observed.find(event => event.target_id === stage?.id && event.detail.code === 'INFERENCE_STARTED')
    const mode = execution?.detail.mode
    const configuredModel = execution?.detail.model ?? inferenceStart?.detail.model
    const attempts = Array.isArray(execution?.detail.attempts) ? execution.detail.attempts : []
    const plan = execution?.detail.plan
    const focus = plan && typeof plan === 'object' && 'focus_company_id' in plan ? plan.focus_company_id : undefined
    return { title, status: stage?.status ?? 'pending', owner: identity(stage?.assignee_id),
      stamp: entry?.created_at, reference: artifact ? `Artifact ${cut(artifact.id)}` : stage ? `Stage ${cut(stage.id)}` : undefined, icon,
      body: stage ? <><strong>{title}</strong><span>{nameFor(agents, stage.assignee_id)} · Attempt {stage.attempt} · {words(stage.status)}</span>
        {(mode === 'deterministic' || mode === 'llm') && <span>Recorded execution mode: {mode === 'llm' ? 'Local LLM' : configuredModel ? 'Deterministic fallback' : 'Deterministic'}</span>}
        {typeof configuredModel === 'string' && <span>Ollama model: {configuredModel}</span>}
        {typeof focus === 'string' && <span>Plan review priority: {words(focus)}</span>}
        {inferenceStart && !execution && <span>Inference started · Event #{inferenceStart.id} · {when(inferenceStart.created_at)}{stage.status === 'cancelled' && ' · Stage cancelled before a result was recorded'}</span>}
        {attempts.map((attempt, index) => <span key={index}>
          Attempt {index + 1} · {words(String(attempt.outcome))} · {attempt.elapsed_ms} ms
          {typeof attempt.load_ms === 'number' && ` · model load ${attempt.load_ms} ms`}
        </span>)}
        <span>{artifact ? `Artifact ${artifact.id} · ${words(artifact.status)}` : 'No artifact recorded for this step.'}</span>
        <span>{entry ? `${words(String(entry.detail.code))} · ${when(entry.created_at)}` : 'Event timestamp not available.'}</span></>
        : <span>No assignment recorded.</span> }
  }
  const planner = make('Planner intake', 'planner', GitBranch, 'STAGE_ACCEPTED')
  const chosen = [...decisions].reverse().find(item => item.chosen_id !== null && item.stage_id !== null)
  const discoveryStep: Step = { title: 'Discovery', status: chosen ? 'completed' : run?.status === 'cancelled' ? 'cancelled' : 'pending', owner: 'Server ranking',
    stamp: chosen?.created_at, reference: chosen && `Decision ${cut(chosen.id)}`, icon: Search, body: discovery }
  const gate = run ? gateState(run, detail) : 'pending'
  const gateEvent = [...observed].reverse().find(event => event.kind === 'validation' && (event.detail.code === 'VALIDATION_PASSED' || event.detail.code === 'VALIDATION_FAILED'))
  const final = make('Final report', 'planner', FileCheck2, 'ARTIFACT_SUBMITTED')
  const steps = [
    { ...planner, status: ['validated', 'rejected', 'submitted'].includes(planner.status) ? 'accepted' : planner.status },
    discoveryStep, make('Research', 'research', Fingerprint), make('Independent review', 'review', ShieldCheck),
    { title: 'Validation gate', status: gate === 'verified' ? 'validated' : gate === 'blocked' ? 'rejected' : gate, owner: 'Server validator', stamp: gateEvent?.created_at,
      reference: gateEvent ? `Event #${gateEvent.id}` : undefined, icon: ShieldCheck,
      body: <a href="#validation-heading" onClick={event => { event.preventDefault(); document.getElementById('validation-heading')?.scrollIntoView({block:'center'}) }}>Inspect recorded checks <ArrowRight size={14} /></a> },
    { ...final, status: gate === 'verified' ? 'validated' : run?.status === 'cancelled' ? 'cancelled' : final.status === 'rejected' ? 'rejected' : 'pending',
      reference: gate === 'verified' ? final.reference : undefined },
  ]
  return <section className="pipeline" aria-labelledby="pipeline-heading"><div className="pipeline-heading">
    <h2 id="pipeline-heading">Collaboration pipeline</h2>{run && <span className="mono">{cut(run.id)}</span>}</div>
    <ol className="pipeline-steps">{steps.map((step, index) => <li key={step.title}><button type="button"
      onClick={() => setSelected(selected === index ? null : index)} aria-expanded={selected === index} className={`${selected === index ? 'is-selected' : ''} step-${step.status}`}>
      <span className="step-top"><step.icon size={17} /><span className="step-index">{String(index + 1).padStart(2, '0')}</span></span>
      <strong>{step.title}</strong><span className="step-owner">{step.owner}</span>
      <Status value={step.status} /><small>{step.stamp ? when(step.stamp) : 'Time not recorded'}</small>
      {step.reference && <small className="mono">{step.reference}</small>}
    </button></li>)}</ol>
    {selected !== null && <div className="pipeline-inspector">{steps[selected].body}</div>}
  </section>
}

export function RecoveryTimeline({ detail, agents, decisions }: { detail: RunDetail; agents: Agent[]; decisions: Decision[] }) {
  if (!detail.recovery.length) return null
  const last = detail.recovery.at(-1)!
  const code = String(last.detail.code)
  const status = code === 'RECOVERY_VERIFIED' ? 'Recovered and verified'
    : detail.status === 'cancelled' ? (detail.reason === 'NETWORK_STOPPED' ? 'Emergency stopped' : 'Cancelled')
    : detail.status === 'failed' ? words(detail.reason ?? 'Recovery failed')
    : code === 'RECOVERY_STARTED' ? 'Recovering' : 'Reassigned'
  return <Panel title="Recovery history" label={`Workflow ${cut(detail.id)} · ${status}`}>
    <div className="disclosure-list">{detail.recovery.map(entry => {
      const evidence = entry.detail
      const assignment = detail.stages.find(stage => stage.id === entry.target_id)
      const decision = decisions.find(item => item.id === evidence.decision_id)
      const failed = typeof evidence.replaces_assignment_id === 'string'
        ? detail.stages.find(stage => stage.id === evidence.replaces_assignment_id) : undefined
      return <details key={entry.id}><summary>
        <div><strong>{words(String(evidence.code))} · Event #{entry.id}</strong>
          <small>{assignment ? `${roleName(assignment.role)} · Attempt ${assignment.attempt} · ${nameFor(agents, assignment.assignee_id)} · ${words(assignment.status)}` : status}
            {' · '}{when(entry.created_at)}</small>
          {typeof evidence.reason === 'string' && <small>{words(evidence.reason)}</small>}
        </div><ChevronDown size={16} />
      </summary>
        <div className="panel-body stack">
          {failed && <p>Replaces {nameFor(agents, failed.assignee_id)} · Attempt {failed.attempt} · <code>{failed.id}</code></p>}
          {assignment && <p>Assignment <code>{assignment.id}</code></p>}
          {typeof evidence.remaining_total === 'number' && <p>Recovery #{String(evidence.recovery_number)} · {evidence.remaining_total} workflow replacements remaining</p>}
          {decision && <div className="table-scroll"><table>
            <caption>Rediscovery decision {decision.id}</caption>
            <thead><tr><th>Agent</th><th>Recorded trust</th><th>Selection outcome</th></tr></thead>
            <tbody>{decision.candidates.map(candidate => <tr key={candidate.agent_id}>
              <td>{nameFor(agents, candidate.agent_id)}</td><td>{candidate.trust_score}</td>
              <td>{candidate.agent_id === decision.chosen_id ? 'Selected replacement'
                : candidate.eligible ? 'Eligible alternative' : candidate.reasons.map(words).join(' · ')}</td>
            </tr>)}</tbody>
          </table></div>}
          <pre>{JSON.stringify(evidence, null, 2)}</pre>
        </div>
      </details>
    })}</div>
  </Panel>
}
