import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Activity, ArrowRight, CircleAlert, CircleStop, GitBranch, LockKeyhole, LogOut,
  Network, Play, Radio, Shield, ShieldAlert, ShieldCheck } from 'lucide-react'
import { api, type OperatorAccess } from './api'
import { Confirm, Empty, Status, when, words, type Confirmation } from './components'
import { useDashboard } from './hooks'
import { AgentNetwork, SecurityCenter, Workflows } from './pages'

const nav = [
  { key: 'live-run', name: 'Live Run', title: 'Live Run', icon: GitBranch, description: 'Follow autonomous research from assignment to independent verification.' },
  { key: 'attack-arena', name: 'Attack Arena', title: 'Attack Arena', icon: ShieldAlert, description: 'Recorded defense outcomes and live security events.' },
  { key: 'agent-directory', name: 'Agent Directory', title: 'Agent Directory', icon: Network, description: 'Inspect agent identities, permissions and verified reputation.' },
] as const
type Page = typeof nav[number]['key']
function route(): Page {
  const value = window.location.hash.slice(1).replace(/^\//, '')
  if (['network', 'trust', 'agent-directory'].includes(value)) return 'agent-directory'
  if (['security', 'attack-arena'].includes(value)) return 'attack-arena'
  return 'live-run'
}

function Brand() {
  return <div className="brand"><span className="brand-mark"><ShieldCheck size={23} strokeWidth={1.8} /></span><div><strong>AgentTrust</strong></div></div>
}
function Login({ onConnect, notice }: { onConnect: (token: string) => void; notice: string }) {
  const [value, setValue] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent) {
    event.preventDefault()
    const token = value.trim()
    if (!token || busy) return
    setBusy(true); setError('')
    try {
      await api({ token }, () => {}).snapshot()
      setValue('')
      onConnect(token)
    } catch (problem) { setError(problem instanceof Error ? problem.message : 'Connection failed.') }
    finally { setBusy(false) }
  }
  return <main className="login-layout"><div className="login-nav"><Brand /><span className="local-tag"><Radio size={14} /> Local network</span></div>
    <div className="login-content"><div className="login-story">
      <div className="login-symbol"><ShieldCheck size={40} strokeWidth={1.4} /></div>
      <h1>Verified work,<br />visible evidence.</h1><p>Follow autonomous research and inspect the evidence behind each verified result.</p>
      <div className="login-features"><span><Network size={16} /> Live collaboration</span><span><Activity size={16} /> Auditable activity</span></div>
    </div><section className="login-panel"><div className="metric-icon blue"><LockKeyhole size={19} /></div>
      <h2>Operator sign-in</h2><p>Open the browser tab started by the local demo launcher. You can also sign in with a recovery token.</p>
      <form onSubmit={submit}><label htmlFor="operator-token">Operator token</label>
        <input id="operator-token" type="password" placeholder="Enter operator token" autoComplete="off" maxLength={512} required value={value} onChange={e => setValue(e.target.value)} />
        {(error || notice) && <p className="error-text" role="alert">{error || notice}</p>}
        <button className="button primary" disabled={busy || !value.trim()}>{busy ? 'Connecting…' : 'Connect to network'} <ArrowRight size={17} /></button>
      </form><small><Shield size={13} /> Token kept in memory for this tab</small>
    </section></div></main>
}

function Console({ access, onExpired, onExit }: { access: OperatorAccess; onExpired: () => void; onExit: () => void }) {
  const client = useMemo(() => api(access, onExpired), [access, onExpired])
  const [page, setPage] = useState<Page>(route)
  const [agent, setAgent] = useState<string>()
  const [run, setRun] = useState<string>()
  const [refresh, setRefresh] = useState(0)
  const [pending, setPending] = useState<Confirmation | null>(null)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState('')
  const [notice, setNotice] = useState('')
  const [logoutError, setLogoutError] = useState('')
  const [signingOut, setSigningOut] = useState(false)
  const { data, events, updated, error } = useDashboard(client, refresh)
  const current = nav.find(item => item.key === page)!
  useEffect(() => {
    const update = () => { setPage(route()); window.scrollTo(0, 0) }
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  const go = (target: Page) => {
    if (target !== page) window.scrollTo(0, 0)
    setPage(target)
    window.location.hash = target
  }
  const requestRefresh = () => setRefresh(value => value + 1)
  const confirm = (item: Confirmation) => { setActionError(''); setPending(item) }
  const stopped = data?.network.status === 'stopped'
  const stale = Boolean(error)
  async function perform(reason: string) {
    if (!pending || busy) return
    setBusy(true); setActionError(''); setNotice('')
    try {
      const result = await client.control(pending.path, reason)
      setPending(null)
      setNotice(`${words(result.status)} · audit event #${result.event_id}${result.cancelled_runs.length ? ` · ${result.cancelled_runs.length} workflow(s) cancelled` : ''}`)
      requestRefresh()
    } catch (e) {
      setActionError(e instanceof Error ? e.message : 'Operator action failed.')
      requestRefresh()
    } finally { setBusy(false) }
  }
  async function signOut() {
    setSigningOut(true)
    setLogoutError('')
    try {
      if ('csrf' in access) await client.logout()
      onExit()
    } catch (error) {
      setLogoutError(error instanceof Error ? error.message : 'Sign out failed. Try again.')
    } finally { setSigningOut(false) }
  }
  return <div className="shell">
    <div className="workspace"><header className="header">
      <Brand /><nav className="primary-nav" aria-label="Dashboard navigation">{nav.map(item =>
        <button key={item.key} onClick={() => go(item.key)} aria-current={page === item.key ? 'page' : undefined}>
          <item.icon size={16} strokeWidth={1.8} />{item.name}</button>)}</nav>
      <div className="header-actions"><span className="operator"><ShieldCheck size={15} /> Operator session</span>
        {stale ? <Status value="failed" label="Backend unavailable" /> : data ? <Status value={data.network.status} label={stopped ? 'Network stopped' : 'Network running'} /> : <Status value="pending" label="Connecting" />}
        <button className={`button ${stopped ? 'secondary' : 'danger'}`} disabled={!data || stale || busy}
          onClick={() => confirm(stopped
            ? { title: 'Resume the network?', description: 'The server will allow fresh workflows. Previously cancelled work stays closed.',
              action: 'Resume network', path: '/network/resume' }
            : { title: 'Stop the entire network?', description: 'The server will cancel active workflows and reject new work until an operator resumes the network.',
              danger: true, action: 'Emergency stop', path: '/network/stop' })}>
          {stopped ? <Play size={15} /> : <CircleStop size={15} />}<span>{stopped ? 'Resume network' : 'Emergency stop'}</span></button>
        <button className="icon-button" aria-label="Sign out" onClick={signOut} disabled={signingOut}><LogOut size={17} /></button>
      </div>
    </header><main className="content" id="main-content">
      <div className="page-intro"><div><h1>{current.title}</h1><p>{current.description}</p></div>
        {page === 'live-run' && data && <div className="intro-stats"><span><b>{data.agents.length}</b> registered</span>
          <span><b>{data.agents.filter(agent => agent.available).length}</b> available</span><span><b>{data.workflow_counts.completed ?? 0}</b> verified runs</span></div>}</div>
      {notice && <div className="banner acknowledged" role="status"><ShieldCheck size={17} /> {notice}<button className="button subtle" onClick={() => setNotice('')}>Dismiss</button></div>}
      {error && <div role="alert" className="banner warning"><CircleAlert size={18} /><span>{error} {data && 'Showing last confirmed data.'}</span><button className="button subtle" onClick={requestRefresh}>Retry</button></div>}
      {logoutError && <div role="alert" className="banner warning"><CircleAlert size={18} /> {logoutError}</div>}
      {stopped && <section role="status" className="banner stopped emergency-banner">
        <CircleStop size={24} aria-hidden="true" /><div>
          <strong>{stale ? 'Last confirmed state: network stopped' : 'Emergency stop active'} · epoch {data.network.epoch}</strong>
          {data.stop_event_id !== null && <p>Emergency-stop event #{data.stop_event_id}</p>}
          <p>Workflow controls are disabled. You can still inspect workflows and resume the network from the header.</p>
          {data.stop_cancelled_runs.length > 0 && <><p>Workflows cancelled by this stop</p>
            <ul>{data.stop_cancelled_runs.map(id => {
              const affected = data.runs.find(item => item.id === id)
              return <li key={id}>{affected ? <button className="text-link" onClick={() => { setRun(id); go('live-run') }}>
                {words(affected.case_id)} · <span className="mono">{id}</span>
              </button> : <span className="mono">{id}</span>}</li>
            })}</ul></>}
        </div>
      </section>}
      {!data ? <Empty icon="network" title={error ? 'Network snapshot unavailable' : 'Loading network snapshot'}>{error ? 'Polling will resume when the backend is reachable.' : 'Reading agents, workflows and network state.'}</Empty> : (() => {
        const common = { data, events, client, stale, refresh: requestRefresh, confirm }
        switch(page) {
          case 'agent-directory': return <AgentNetwork {...common} key={agent ?? 'default'} selected={agent} setSelected={setAgent} />
          case 'live-run': return <Workflows {...common} selected={run} setSelected={setRun} />
          case 'attack-arena': return <SecurityCenter {...common} />
        }
      })()}
      {updated && <footer className="footer"><span><i />{stale ? 'Last confirmed snapshot' : 'Live polling'}</span><span>Updated {when(new Date(updated).toISOString())}</span></footer>}
    </main></div>
    {pending && <Confirm item={pending} busy={busy} error={actionError} onClose={() => setPending(null)} onConfirm={perform} />}
  </div>
}

function takeBootstrap(): string | null {
  if (!window.location.hash.startsWith('#bootstrap=')) return null
  const fragment = window.location.hash
  window.history.replaceState(null, '', window.location.pathname + window.location.search)
  return new URLSearchParams(fragment.slice(1)).get('bootstrap')
}

// Scrub the initial fragment before rendering any dashboard components.
let initialCode = takeBootstrap()
let initialSession: Promise<OperatorAccess> | undefined

export default function App() {
  const [access, setAccess] = useState<OperatorAccess | null>(null)
  const [notice, setNotice] = useState('')
  const [checking, setChecking] = useState(true)
  const expire = useCallback(() => { setAccess(null); setNotice('Your operator session ended. Reopen using the demo launcher or enter a recovery token.') }, [])
  const exit = useCallback(() => { setAccess(null); setNotice('') }, [])
  useEffect(() => {
    let attempt = 0
    const client = api(null, () => {})
    const connect = async (exchange?: Promise<OperatorAccess>) => {
      const id = ++attempt
      try {
        let session: OperatorAccess | undefined
        if (exchange) {
          try {
            session = await exchange
          } catch {
            // An already signed-in tab can continue with its existing session.
          }
        }
        session ??= await client.session()
        if (id === attempt) {
          setAccess(session)
          setNotice('')
        }
      } catch {
        if (id === attempt && exchange) setNotice('The sign-in link is expired or unavailable. Use the local demo launcher or enter a recovery token.')
      } finally {
        if (id === attempt) setChecking(false)
      }
    }
    if (initialCode) {
      initialSession = client.exchange(initialCode)
      initialCode = null
    }
    void connect(initialSession)
    const onHash = () => {
      const code = takeBootstrap()
      if (code) void connect(client.exchange(code))
    }
    window.addEventListener('hashchange', onHash)
    return () => { attempt++; window.removeEventListener('hashchange', onHash) }
  }, [])
  if (checking) return <main className="login-layout"><div className="login-nav"><Brand /></div><Empty icon="lock" title="Checking operator session" /></main>
  return access ? <Console access={access} onExpired={expire} onExit={exit} /> : <Login onConnect={token => setAccess({ token })} notice={notice} />
}
