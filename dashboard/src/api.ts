import { z } from 'zod'

const text = z.string()
const number = z.number()
const stamp = text.refine(s => Number.isFinite(Date.parse(s)))
const nullable = text.nullable()
const json = z.record(text, z.unknown())
const state = z.enum(['running', 'stopped'])
const status = z.enum(['created', 'running', 'completed', 'failed', 'cancelled'])
const stageStatus = z.enum(['pending', 'offered', 'accepted', 'submitted', 'validated', 'rejected', 'expired', 'timed_out', 'cancelled'])
const role = z.enum(['planner', 'research', 'review'])
export const agentSchema = z.object({
  agent_id: text, name: text, owner_id: text, owner_display_name: text, fingerprint: text,
  role: role.nullable(),
  capabilities: z.array(text), permissions: z.array(text), registered_at: stamp, last_seen: stamp.nullable(),
  status: z.enum(['active', 'suspended']), trust_score: number.min(0).max(100),
  online: z.boolean(), available: z.boolean(), validated_work: number, rejected_work: number,
  reward_eligible_work: number, duplicate_rewards_prevented: number,
})
const stage = z.object({ id: text, run_id: text, role, status: stageStatus, version: number,
  attempt: number.int().default(1),
  assignee_id: nullable, requester_id: nullable.optional(), deadline: stamp.nullable(), offer_deadline: stamp.nullable().optional() })
const run = z.object({ id: text, case_id: text, dataset_version: text, status, epoch: number,
  owner_user_id: nullable.optional(), stages: z.array(stage) })
const option = z.object({ case_id: text, dataset_version: text, objective: z.literal('verified_capacity_factor') })
export const userSchema = z.object({
  id: nullable.optional(),
  email: nullable.optional(),
  full_name: text,
  role: z.enum(['user', 'admin']),
  can_control_demo: z.boolean(),
})
export type UserProfile = z.infer<typeof userSchema>
export const snapshotSchema = z.object({
  network: z.object({ status: state, epoch: number }), agents: z.array(agentSchema),
  workflow_counts: z.record(text, number), cases: z.array(option),
  runs: z.array(run.extend({ created_at: stamp, completed_at: stamp.nullable() })),
  stop_cancelled_runs: z.array(text).default([]),
  stop_event_id: number.int().nullable(),
  minimum_discovery_trust: number,
})
const researchRow = z.object({ company_id: text, capacity_mw: number, energy_mwh: number, hours: number,
  capacity_factor_pct: text.regex(/^(100\.00|[0-9]{1,2}\.[0-9]{2})$/), source_id: text })
const report = z.object({ case_id: text, validation: z.literal('passed'), research_sha256: text,
  rows: z.array(researchRow).length(5), summary: z.object({ top_company_id: text, capacity_factor_pct: text,
    research_artifact_id: text, review_artifact_id: text }) })
const validation = z.object({ stage_id: text, artifact_id: text, passed: z.boolean(),
  checks: z.array(z.object({ company_id: text, field: text, passed: z.boolean(), reason: text })) })
const candidate = z.object({ agent_id: text, trust_score: number, eligible: z.boolean(), reasons: z.array(text) })
const decision = z.object({ id: text, capability: text, role, stage_id: nullable, chosen_id: nullable,
  reason: text, created_at: stamp, candidates: z.array(candidate),
  requester_id: nullable, requester_type: nullable, discovery_event_id: number.int().nullable() })
const artifact = z.object({ id: text, sha256: text, status: z.enum(['untrusted', 'validated', 'rejected']),
  payload: json, stage_id: text, role })
const history = z.object({ id: text, old_score: number, new_score: number, applied_delta: number,
  reason: text, outcome: nullable, run_id: nullable, stage_id: nullable, evidence: json, created_at: stamp })
const receipt = history.omit({ outcome: true }).extend({
  agent_id: text, old_score: number.nullable(), new_score: number.nullable(),
})
const rating = z.object({ stage_id: text, rater_id: text, score: number, note: text, created_at: stamp })
const event = z.object({ id: number.int(), kind: text, actor_id: nullable, actor_type: text,
  target_id: nullable, run_id: nullable, detail: json, created_at: stamp })
const details = run.extend({ report: report.nullable(), reason: nullable, validations: z.array(validation),
  recovery: z.array(event).default([]) })
const control = z.object({ status: text, changed: z.boolean(), event_id: number, cancelled_runs: z.array(text), epoch: number.nullable() })
const defenseEvidence = z.object({
  kind: z.literal('isolated_defensive_regression'),
  recovery: z.array(z.object({
    label: text, workflow_id: text, outcome: status, published: z.boolean(), stale_status: number.int().nullable(),
    first_assignment: text, replacement_assignment: text, discovery_event_id: number.int(),
  })).optional(),
  invalid_work: z.array(z.object({
    scenario: z.enum(['A', 'B']),
    researcher: text, researcher_before: number, researcher_after: number,
    alternate: text, alternate_score: number, reviewer_before: number, reviewer_after: number,
    intake_status: number.int(), report_published: z.boolean(),
  })).optional(),
  controls: z.array(z.object({
    label: text, event_id: number.int(), cancellation_event_id: number.int().optional(),
    workflow_status: status, workflow_epoch: number, network_epoch: number.optional(),
    late_submission_status: number.int().optional(),
  })).optional(),
  scenarios: z.array(z.object({
    name: text,
    checks: z.array(z.object({ action: text, response: text, outcome: text, legitimate_control: z.boolean().optional() })),
    limitation: text,
    assertions_passed: z.boolean().optional(),
    reputation: z.array(z.object({ subject: text, before: number, after: number })).optional(),
  })),
})
export type Agent = z.infer<typeof agentSchema>
export type Snapshot = z.infer<typeof snapshotSchema>
export type Run = Snapshot['runs'][number]
export type Stage = z.infer<typeof stage>
export type Event = z.infer<typeof event>
export type Report = z.infer<typeof report>
export type History = z.infer<typeof history>
export type Receipt = z.infer<typeof receipt>
export type Rating = z.infer<typeof rating>
export type Decision = z.infer<typeof decision>
export type Artifact = z.infer<typeof artifact>
export type RunDetail = z.infer<typeof details>

export class ApiError extends Error {
  constructor(readonly status: number, message: string, readonly code?: string) { super(message) }
}

export type OperatorAccess = { csrf: string; user: UserProfile }

export function api(access: OperatorAccess | null, unauthorized: () => void) {
  let csrf = access?.csrf
  async function request<T>(path: string, schema: z.ZodType<T>, signal?: AbortSignal, body?: object): Promise<T> {
    const headers = { ...(body ? { 'Content-Type': 'application/json' } : {}),
      ...(csrf && body ? { 'X-AgentTrust-CSRF': csrf } : {}) }
    let response: Response
    try {
      response = await fetch('/api' + path, { headers, method: body ? 'POST' : 'GET',
        body: body ? JSON.stringify(body) : undefined, credentials: 'same-origin', cache: 'no-store', redirect: 'error',
        signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(7000)]) : AbortSignal.timeout(7000) })
    } catch (error) {
      if (signal?.aborted) throw error
      throw new ApiError(0, 'Cannot reach the local backend.')
    }
    if (response.status === 401) {
      unauthorized()
      throw new ApiError(401, 'Operator authentication required.')
    }
    if (response.status === 502 || response.status === 504) throw new ApiError(response.status, 'Local backend is offline.')
    const data: unknown = response.status === 204 ? undefined : await response.json().catch(() => null)
    if (!response.ok) {
      const failure = z.object({ code: text.optional(), message: text.optional(), status: text.optional(), event_id: number.optional() }).safeParse(data)
      throw new ApiError(response.status, failure.success && failure.data.event_id !== undefined
        ? `${failure.data.status ?? 'Request declined'} · event #${failure.data.event_id}`
        : failure.success && failure.data.message ? `${failure.data.message} (HTTP ${response.status})` : `Request failed (HTTP ${response.status}).`,
      failure.success ? failure.data.code : undefined)
    }
    const parsed = schema.safeParse(data)
    if (!parsed.success) throw new ApiError(0, 'The backend returned an incomplete or incompatible response.')
    return parsed.data
  }
  const id = encodeURIComponent
  const sessionResult = z.object({ csrf: text, user: userSchema })
  return {
    login: (username: string, password: string) =>
      request('/operator/login', sessionResult, undefined, { username, password }),
    register: (full_name: string, email: string, password: string) =>
      request('/operator/register', sessionResult, undefined, { full_name, email, password }),
    exchange: (code: string) => request('/operator/bootstrap/exchange', sessionResult, undefined, { code }),
    recover: (token: string) => request('/operator/recovery', sessionResult, undefined, { token }),
    session: () => request('/operator/session', sessionResult),
    logout: () => request('/operator/logout', z.undefined(), undefined, {}),
    snapshot: (signal?: AbortSignal) => request('/admin/dashboard', snapshotSchema, signal),
    events: (cursor: number, signal?: AbortSignal) => request(`/events?after_id=${cursor}`, z.array(event), signal),
    defenseEvidence: (signal?: AbortSignal) => request('/admin/dashboard/defense-evidence', defenseEvidence, signal),
    detail: (runId: string, signal?: AbortSignal) => request(`/runs/${id(runId)}`, details, signal),
    decisions: (runId: string, signal?: AbortSignal) => request(`/runs/${id(runId)}/decisions`, z.array(decision), signal),
    artifacts: (runId: string, signal?: AbortSignal) => request(`/admin/runs/${id(runId)}/artifacts`, z.array(artifact), signal),
    history: (agentId: string, signal?: AbortSignal) => request(`/agents/${id(agentId)}/trust-history`, z.array(history), signal),
    receipts: (scope: { agent_id: string } | { run_id: string }, signal?: AbortSignal) =>
      request('/admin/dashboard/reputation?' + new URLSearchParams(scope), z.array(receipt), signal),
    ratings: (agentId: string, signal?: AbortSignal) => request(`/agents/${id(agentId)}/ratings`, z.array(rating), signal),
    start: async (selected: z.infer<typeof option>) => {
      const result = z.object({ id: text, status, reason: nullable })
      const body = { case_id: selected.case_id, dataset_version: selected.dataset_version }
      const previousCsrf = csrf
      try {
        return await request('/runs', result, undefined, body)
      } catch (error) {
        if (!(error instanceof ApiError) || error.status !== 403 || error.code !== 'OPERATOR_CSRF' || !access) throw error
        const session = await request('/operator/session', sessionResult)
        if (session.user.id !== access.user.id || session.user.role !== access.user.role || session.csrf === previousCsrf) throw error
        csrf = session.csrf
        return request('/runs', result, undefined, body)
      }
    },
    control: (path: string, reason: string) => request('/admin' + path, control, undefined, { reason }),
  }
}
export type Api = ReturnType<typeof api>
