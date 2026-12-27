import { useEffect, useMemo, useRef, useState, type ReactNode, type FormEvent, type RefObject } from 'react'
import { Activity, ArrowDownRight, ArrowUpRight, Bot, CalendarClock, CheckCircle2, ChevronRight, CircleOff, Maximize,
  Crosshair, Fingerprint, GitBranch, LockKeyhole, Network, ShieldAlert, ShieldCheck, X } from 'lucide-react'
import { Background, Handle, MarkerType, Position, ReactFlow, useReactFlow, type Edge, type Node, type NodeProps } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import type { Agent, Event, Run, Stage } from './api'

export const cut = (id: string | null | undefined) => id ? id.slice(0, 8) : '—'
export const words = (value: string) => /^case-[a-z]$/.test(value) ? `Case ${value.at(-1)?.toUpperCase()}`
  : value.replaceAll('_', ' ').replaceAll('-', ' ').toLowerCase().replace(/^./, s => s.toUpperCase())
export const when = (time: string | null | undefined) => time
  ? new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(new Date(time)) : '—'
export const roleName = (role: string) => ({ planner: 'Planner', research: 'Researcher', review: 'Reviewer' }[role] ?? words(role))
export const nameFor = (agents: Agent[], id: string | null | undefined) => agents.find(a => a.agent_id === id)?.name ?? cut(id)
export function Identicon({ fingerprint }: { fingerprint: string }) {
  const pattern = Number.parseInt(fingerprint.slice(0, 4), 16)
  const tone = Number.parseInt(fingerprint.slice(4, 6), 16) % 4
  return <span className={`identicon identicon-${tone}`} aria-hidden="true">
    {Array.from({ length: 25 }, (_, index) => {
      const column = index % 5
      const bit = Math.floor(index / 5) * 3 + Math.min(column, 4 - column)
      return <i key={index} className={pattern & (1 << bit) ? 'filled' : undefined} />
    })}
  </span>
}

export function AgentIdentity({ agent }: { agent: Agent }) {
  return <span className="agent-identity"><Identicon fingerprint={agent.fingerprint} />
    <span><strong>{agent.name}</strong><small>{agent.owner_display_name}</small></span>
  </span>
}
export const toneFor = (state: string) => ['active', 'available', 'online', 'completed', 'validated', 'passed', 'running'].includes(state) ? 'green'
  : ['failed', 'rejected', 'stopped', 'timed_out', 'suspended'].includes(state) ? 'red'
    : ['offered', 'expired', 'busy', 'untrusted'].includes(state) ? 'amber'
      : ['accepted', 'submitted'].includes(state) ? 'blue' : 'muted'
export function Status({ value, label }: { value: string, label?: string }) {
  return <span className={`status ${toneFor(value)}`}><i />{label ?? words(value)}</span>
}
export function Panel({ title, label, action, children, className = '' }: {
  title: string, label?: string, action?: ReactNode, children: ReactNode, className?: string
}) {
  return <section className={`panel ${className}`}><div className="panel-head"><div><h2>{title}</h2>{label && <p>{label}</p>}</div>{action}</div>{children}</section>
}
export function Empty({ title, children, icon = 'activity' }: { title: string, children?: ReactNode, icon?: 'activity' | 'network' | 'lock' }) {
  const Icon = icon === 'network' ? Network : icon === 'lock' ? LockKeyhole : Activity
  return <div className="empty"><div className="empty-icon"><Icon size={21} /></div><strong>{title}</strong>{children && <p>{children}</p>}</div>
}
export function Delta({ value }: { value: number }) {
  const Icon = value < 0 ? ArrowDownRight : ArrowUpRight
  return <span className={`delta ${value < 0 ? 'red' : value > 0 ? 'green' : 'muted'}`}>{value !== 0 && <Icon size={13} />}{value > 0 ? '+' : ''}{value}</span>
}

type AgentNode = Node<{ agent: Agent; selected: boolean }, 'agent'>
function AgentCard({ data }: NodeProps<AgentNode>) {
  const {agent, selected} = data
  const connection = agent.status === 'suspended' ? 'suspended' : !agent.online ? 'offline' : agent.available ? 'available' : 'busy'
  return <div className={`agent-node ${selected ? 'selected' : ''}`}>
    <Handle type="target" position={Position.Left} isConnectable={false} />
    <div className="node-top"><AgentIdentity agent={agent} /><span className={`node-light ${toneFor(connection)}`} /></div>
    <p>{agent.capabilities.join(' / ').replaceAll('_', ' ')}</p>
    <div className="node-foot"><span>{words(connection)}</span><b>{agent.trust_score}<small> trust</small></b></div>
    <Handle type="source" position={Position.Right} isConnectable={false} />
  </div>
}
const nodeTypes = { agent: AgentCard }
const graphFit = { padding: { left: '24px', right: '24px', top: '18px', bottom: '44px' }, maxZoom: 1.12 } as const
function FitGraph({ signature, container }: { signature: string; container: RefObject<HTMLDivElement | null> }) {
  const { fitView } = useReactFlow()
  useEffect(() => {
    let frame = 0
    const fit = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => { void fitView(graphFit) })
    }
    const observer = new ResizeObserver(fit)
    if (container.current) observer.observe(container.current)
    fit()
    return () => { observer.disconnect(); cancelAnimationFrame(frame) }
  }, [signature, fitView, container])
  return <button className="graph-fit icon-button" title="Fit graph" aria-label="Fit graph"
    onClick={() => void fitView(graphFit)}><Maximize size={14} /></button>
}
function lanes(agent: Agent) {
  return agent.capabilities.includes('plan') ? 0 : agent.capabilities.includes('fact_check') ? 2 : 1
}
export function Topology({ agents, run, selected, onSelect, tall = false }: {
  agents: Agent[], run: Run | undefined, selected?: string, onSelect: (id: string) => void, tall?: boolean
}) {
  const container = useRef<HTMLDivElement>(null)
  const { nodes, edges } = useMemo(() => {
    const vertical = [0, 0, 0]
    const nodes: AgentNode[] = [...agents].sort((a, b) => lanes(a) - lanes(b) || a.name.localeCompare(b.name)).map(agent => {
      const column = lanes(agent)
      return { id: agent.agent_id, type: 'agent', draggable: false,
        position: { x: column * 214, y: vertical[column]++ * 142 + (column === 1 ? 0 : 97) },
        data: {agent, selected: selected === agent.agent_id}, ariaLabel: `${agent.name}, trust ${agent.trust_score}` }
    })
    const edges: Edge[] = (run?.stages ?? []).flatMap(stage =>
      stage.requester_id && stage.assignee_id && stage.status !== 'expired' ? [{
        id: stage.id, source: stage.requester_id, target: stage.assignee_id, type: 'smoothstep',
        label: roleName(stage.role), style: { stroke: '#55765e', strokeWidth: 1.8 },
        labelStyle: { fill: '#293f30', fontSize: 10 }, labelBgStyle: { fill: '#edf0e7' },
        markerEnd: { type: MarkerType.ArrowClosed, color: '#55765e', width: 16, height: 16 },
      }] : [])
    return { nodes, edges }
  }, [agents, run, selected])
  if (!agents.length) return <div className={`graph empty-graph ${tall ? 'tall' : ''}`}><Empty icon="network" title="No registered agents">Agents appear here after enrollment.</Empty></div>
  return <div ref={container} className={`graph ${tall ? 'tall' : ''}`}>
    <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView minZoom={.25} maxZoom={2}
      fitViewOptions={graphFit} nodesConnectable={false}
      onNodeClick={(_, node) => onSelect(node.id)} onSelectionChange={({ nodes: picked }) => {
        if (picked.length) onSelect(picked[0].id)
      }} proOptions={{ hideAttribution: true }} zoomOnScroll={false} panOnScroll={false}>
      <Background gap={18} size={1.2} color="#c4d0bd" />
      <FitGraph signature={nodes.map(node => node.id).join(',')} container={container} />
    </ReactFlow>
    <div className="graph-footer"><span><i className="graph-dot" /> Registered identity</span><span><i className="graph-edge" /> Recorded delegation</span></div>
  </div>
}

export function eventLabel(event: Event) {
  return typeof event.detail.code === 'string' ? words(event.detail.code) : words(event.kind)
}
export function severity(event: Event) {
  const code = String(event.detail.code ?? '')
  if (/FAILED|DECREASED|STOPPED|REJECTED/.test(code) || event.kind === 'denial') return 'warning'
  if (/PASSED|INCREASED|COMPLETED|REGISTERED/.test(code)) return 'success'
  return 'info'
}
export function ActivityList({ events, agents, compact = false, onInspect }: {
  events: Event[], agents: Agent[], compact?: boolean, onInspect?: (event: Event) => void
}) {
  if (!events.length) return <Empty title="No events to display">Audit events will appear as the network runs.</Empty>
  return <ul className="activity-list">{events.map(event => {
    const level = severity(event)
    const Icon = level === 'warning' ? ShieldAlert : level === 'success' ? CheckCircle2
      : event.kind === 'discovery' ? Crosshair : event.kind === 'authentication' ? Fingerprint : Activity
    const actor = event.actor_id && event.actor_type === 'agent' ? nameFor(agents, event.actor_id) : words(event.actor_type)
    return <li key={event.id}><button type="button" className="event-row" onClick={() => onInspect?.(event)} disabled={!onInspect}>
      <span className={`activity-icon ${level}`}><Icon size={15} /></span>
      <span className="event-copy"><strong>{eventLabel(event)}</strong><small>{actor} {event.run_id ? `· run ${cut(event.run_id)}` : `· event #${event.id}`}</small></span>
      <time title={event.created_at}>{compact ? new Date(event.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : when(event.created_at)}</time>
      {onInspect && <ChevronRight size={14} className="dim" />}
    </button></li>
  })}</ul>
}

export function RunRows({ runs, onSelect }: { runs: Run[], onSelect: (id: string) => void }) {
  if (!runs.length) return <Empty title="No workflows yet" icon="network">Start a case to see live assignments and progress.</Empty>
  return <div className="table-scroll"><table><thead><tr><th>Workflow</th><th>Status</th><th>Stages</th><th>Created</th><th aria-label="Open workflow" /></tr></thead><tbody>
    {runs.map(run => <tr key={run.id}><td><button className="text-link" onClick={() => onSelect(run.id)}>{words(run.case_id)}</button><small className="mono row-sub">{cut(run.id)}</small></td>
      <td><Status value={run.status} /></td><td><div className="stage-bars">{['planner', 'research', 'review'].map(role => {
        const state = run.stages.filter(s => s.role === role).at(-1)?.status ?? 'pending'
        return <span key={role} className={toneFor(state)} title={`${roleName(role)}: ${words(state)}`} />
      })}</div></td><td className="dim date-cell">{when(run.created_at)}</td><td><button className="icon-button" aria-label={`Open ${run.case_id} ${cut(run.id)}`} onClick={() => onSelect(run.id)}><ChevronRight size={17} /></button></td></tr>)}
  </tbody></table></div>
}

export function StageTimeline({ run, agents, verified }: { run: Run, agents: Agent[], verified: boolean }) {
  const stages = ['planner', 'research', 'review'].map(role => run.stages.filter(s => s.role === role).at(-1))
  const label = (stage: Stage | undefined, i: number) => stage ? nameFor(agents, stage.assignee_id) : ['Awaiting assignment', 'After Planner accepts', 'After research submission'][i]
  const stepIcons = [GitBranch, Bot, ShieldCheck, Crosshair, CheckCircle2]
  const validation = stages.slice(1).some(s => s?.status === 'rejected') ? 'rejected'
    : stages.slice(1).every(s => s?.status === 'validated') ? 'validated' : 'pending'
  return <ol className="timeline">{[...stages, undefined, undefined].map((stage, i) => {
    const Icon = stepIcons[i]
    const state = i < 3 ? stage?.status ?? 'pending' : i === 3 ? validation : verified ? 'completed' : 'pending'
    const deadline = stage?.status === 'offered' ? stage.offer_deadline : stage?.deadline
    return <li key={i}><div className={`timeline-icon ${toneFor(state)}`}><Icon size={16} /></div><div><strong>{['Planner', 'Research', 'Review', 'Independent validation', 'Verified final report'][i]}</strong>
      <small>{i < 3 ? label(stage, i) : i === 3 ? 'Canonical sources and review checks' : 'Published after verification'}</small>
      {deadline && <small className="deadline"><CalendarClock size={12} /> {when(deadline)}</small>}</div><Status value={state} /></li>
  })}</ol>
}

export type Confirmation = { title: string; description: string; action: string; path: string; danger?: boolean }
export function Confirm({ item, busy, error, onClose, onConfirm }: {
  item: Confirmation, busy: boolean, error: string, onClose: () => void, onConfirm: (reason: string) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [reason, setReason] = useState('')
  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
    return () => { if (element?.open) element.close() }
  }, [])
  const submit = (event: FormEvent) => { event.preventDefault(); if (reason.trim() && !busy) onConfirm(reason.trim()) }
  return <dialog ref={dialog} onCancel={event => { event.preventDefault(); if (!busy) onClose() }} aria-labelledby="confirm-title">
    <form onSubmit={submit} className="confirm-form"><div className="confirm-head"><span className={`confirm-icon ${item.danger ? 'red' : 'blue'}`}>{item.danger ? <CircleOff size={21} /> : <ShieldCheck size={21} />}</span>
      <button className="icon-button" type="button" aria-label="Close confirmation" disabled={busy} onClick={onClose}><X size={19} /></button></div>
      <h2 id="confirm-title">{item.title}</h2><p>{item.description}</p>
      <label htmlFor="reason">Reason for audit log</label><textarea autoFocus id="reason" required maxLength={256} value={reason} onChange={event => setReason(event.target.value)} />
      {error && <p className="error-text" role="alert">{error}</p>}
      <div className="confirm-actions"><button type="button" className="button secondary" onClick={onClose} disabled={busy}>Back</button>
        <button type="submit" className={`button ${item.danger ? 'danger solid' : 'primary'}`} disabled={busy || !reason.trim()}>{busy ? 'Waiting for backend…' : item.action}</button></div>
    </form>
  </dialog>
}
