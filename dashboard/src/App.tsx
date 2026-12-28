import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Activity, ArrowRight, CircleAlert, CircleStop, Eye, EyeOff, GitBranch, LockKeyhole, LogOut,
  Network, Play, Radio, Shield, ShieldAlert, ShieldCheck } from 'lucide-react'
import { api, ApiError, type OperatorAccess } from './api'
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
function Login({ onConnect, notice }: { onConnect: (access: OperatorAccess) => void; notice: string }) {
  const [mode, setMode] = useState<'signin' | 'register' | 'recovery'>('signin')
  const [username, setUsername] = useState('')
  const [fullName, setFullName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [showConfirm, setShowConfirm] = useState(false)
  const [tokenValue, setTokenValue] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const switchMode = (next: 'signin' | 'register' | 'recovery') => {
    setMode(next)
    setError('')
    setPassword('')
    setConfirmPassword('')
    setShowPassword(false)
    setShowConfirm(false)
  }

  async function submitCredentials(event: FormEvent) {
    event.preventDefault()
    const user = username.trim()
    if (!user || !password || busy) return
    setBusy(true); setError('')
    try {
      const session = await api(null, () => {}).login(user, password)
      setPassword('')
      onConnect(session)
    } catch (problem) {
      if (problem instanceof ApiError && problem.status === 401) {
        setError('Invalid email or password.')
      } else if (problem instanceof ApiError && problem.status === 429) {
        setError('Too many sign-in attempts. Wait a minute and try again.')
      } else {
        setError(problem instanceof Error ? problem.message : 'Sign-in failed.')
      }
    } finally { setBusy(false) }
  }

  async function submitRegister(event: FormEvent) {
    event.preventDefault()
    const name = fullName.trim()
    const mail = email.trim()
    if (!name || !mail || !password || !confirmPassword || busy) return
    if (password !== confirmPassword) {
      setError('Passwords do not match.')
      return
    }
    setBusy(true); setError('')
    try {
      const session = await api(null, () => {}).register(name, mail, password)
      setPassword(''); setConfirmPassword('')
      onConnect(session)
    } catch (problem) {
      if (problem instanceof ApiError && problem.status === 409) {
        setError('An account with this email already exists.')
      } else if (problem instanceof ApiError && problem.status === 422) {
        setError('Use a valid email and a password of 10+ chars with upper, lower, number, and symbol.')
      } else if (problem instanceof ApiError && problem.status === 429) {
        setError('Too many registration attempts. Wait a minute and try again.')
      } else {
        setError(problem instanceof Error ? problem.message : 'Registration failed.')
      }
    } finally { setBusy(false) }
  }

  async function submitRecovery(event: FormEvent) {
    event.preventDefault()
    const token = tokenValue.trim()
    if (!token || busy) return
    setBusy(true); setError('')
    try {
      const session = await api(null, () => {}).recover(token)
      setTokenValue('')
      onConnect(session)
    } catch (problem) { setError(problem instanceof Error ? problem.message : 'Connection failed.') }
    finally { setBusy(false) }
  }

  return <main className="login-layout"><div className="login-nav"><Brand /><span className="local-tag"><Radio size={14} /> Local network</span></div>
    <div className="login-content"><div className="login-story">
      <div className="login-symbol"><ShieldCheck size={40} strokeWidth={1.4} /></div>
      <h1>Verified work,<br />visible evidence.</h1><p>Follow autonomous research and inspect the evidence behind each verified result.</p>
      <div className="login-features"><span><Network size={16} /> Live collaboration</span><span><Activity size={16} /> Auditable activity</span></div>
    </div><section className="login-panel"><div className="metric-icon blue"><LockKeyhole size={19} /></div>
      {mode === 'signin' && <>
        <h2>Welcome to AgentTrust</h2><p>Sign in with your account or operator credentials, or open the tab started by the local demo launcher.</p>
        <form onSubmit={submitCredentials}>
          <label htmlFor="operator-username">Email or username</label>
          <input id="operator-username" type="text" placeholder="Enter email or username" autoComplete="username" maxLength={254} required value={username} onChange={e => setUsername(e.target.value)} />
          <label htmlFor="operator-password">Password</label>
          <div className="password-field">
            <input id="operator-password" type={showPassword ? 'text' : 'password'} placeholder="Enter password" autoComplete="current-password" maxLength={256} required value={password} onChange={e => setPassword(e.target.value)} />
            <button type="button" className="icon-button password-toggle" aria-label={showPassword ? 'Hide password' : 'Show password'} onClick={() => setShowPassword(value => !value)}>
              {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
            </button>
          </div>
          {(error || notice) && <p className="error-text" role="alert">{error || notice}</p>}
          <button className="button primary" disabled={busy || !username.trim() || !password}>{busy ? 'Signing in…' : 'Sign in'} <ArrowRight size={17} /></button>
        </form>
        <div className="login-secondary">
          <button type="button" className="text-link recovery-toggle" onClick={() => switchMode('register')}>Create account</button>
          <button type="button" className="text-link recovery-toggle" onClick={() => switchMode('recovery')}>Use a recovery token instead</button>
        </div>
        <small><Shield size={13} /> Session protected with HttpOnly cookies and CSRF</small>
      </>}
      {mode === 'register' && <>
        <h2>Create account</h2><p>Register a new AgentTrust user account to initiate research workflows and inspect verification evidence.</p>
        <form onSubmit={submitRegister}>
          <label htmlFor="register-name">Full name</label>
          <input id="register-name" type="text" placeholder="Enter full name" autoComplete="name" maxLength={120} required value={fullName} onChange={e => setFullName(e.target.value)} />
          <label htmlFor="register-email">Email address</label>
          <input id="register-email" type="email" placeholder="you@example.com" autoComplete="email" maxLength={254} required value={email} onChange={e => setEmail(e.target.value)} />
          <label htmlFor="register-password">Password</label>
          <div className="password-field">
            <input id="register-password" type={showPassword ? 'text' : 'password'} placeholder="Create a strong password" autoComplete="new-password" maxLength={128} required value={password} onChange={e => setPassword(e.target.value)} />
            <button type="button" className="icon-button password-toggle" aria-label={showPassword ? 'Hide password' : 'Show password'} onClick={() => setShowPassword(value => !value)}>
              {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
            </button>
          </div>
          <label htmlFor="register-confirm">Confirm password</label>
          <div className="password-field">
            <input id="register-confirm" type={showConfirm ? 'text' : 'password'} placeholder="Confirm password" autoComplete="new-password" maxLength={128} required value={confirmPassword} onChange={e => setConfirmPassword(e.target.value)} />
            <button type="button" className="icon-button password-toggle" aria-label={showConfirm ? 'Hide confirm password' : 'Show confirm password'} onClick={() => setShowConfirm(value => !value)}>
              {showConfirm ? <EyeOff size={16} /> : <Eye size={16} />}
            </button>
          </div>
          <p className="quiet">Use 10+ characters with uppercase, lowercase, number, and symbol.</p>
          {(error || notice) && <p className="error-text" role="alert">{error || notice}</p>}
          <button className="button primary" disabled={busy || !fullName.trim() || !email.trim() || !password || !confirmPassword}>{busy ? 'Creating account…' : 'Create account'} <ArrowRight size={17} /></button>
        </form>
        <div className="login-secondary">
          <button type="button" className="text-link recovery-toggle" onClick={() => switchMode('signin')}>Back to sign in</button>
        </div>
        <small><Shield size={13} /> Passwords hashed with Argon2id on the server</small>
      </>}
      {mode === 'recovery' && <>
        <h2>Recovery token sign-in</h2><p>Enter an operator recovery token for emergency administrative access.</p>
        <form onSubmit={submitRecovery}>
          <label htmlFor="operator-token">Recovery token</label>
          <input id="operator-token" type="password" placeholder="Enter recovery token" autoComplete="off" maxLength={512} required value={tokenValue} onChange={e => setTokenValue(e.target.value)} />
          {(error || notice) && <p className="error-text" role="alert">{error || notice}</p>}
          <button className="button primary" disabled={busy || !tokenValue.trim()}>{busy ? 'Connecting…' : 'Connect with recovery token'} <ArrowRight size={17} /></button>
        </form>
        <div className="login-secondary">
          <button type="button" className="text-link recovery-toggle" onClick={() => switchMode('signin')}>Back to sign in</button>
        </div>
        <small><Shield size={13} /> Recovery token kept in memory for this tab</small>
      </>}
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
      await client.logout()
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
      <div className="header-actions"><span className="operator"><ShieldCheck size={15} /> {access.user.full_name}</span>
        {stale ? <Status value="failed" label="Backend unavailable" /> : data ? <Status value={data.network.status} label={stopped ? 'Network stopped' : 'Network running'} /> : <Status value="pending" label="Connecting" />}
        {access.user.can_control_demo && <button className={`button ${stopped ? 'secondary' : 'danger'}`} disabled={!data || stale || busy}
          onClick={() => confirm(stopped
            ? { title: 'Resume the network?', description: 'The server will allow fresh workflows. Previously cancelled work stays closed.',
              action: 'Resume network', path: '/network/resume' }
            : { title: 'Stop the entire network?', description: 'The server will cancel active workflows and reject new work until an operator resumes the network.',
              danger: true, action: 'Emergency stop', path: '/network/stop' })}>
          {stopped ? <Play size={15} /> : <CircleStop size={15} />}<span>{stopped ? 'Resume network' : 'Emergency stop'}</span></button>}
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
        const common = { data, events, client, stale, refresh: requestRefresh, confirm, user: access.user }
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
  return access ? <Console access={access} onExpired={expire} onExit={exit} /> : <Login onConnect={setAccess} notice={notice} />
}
