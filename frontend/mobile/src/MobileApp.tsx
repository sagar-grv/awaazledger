import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { Activity as ActivityIcon, ArrowLeft, AudioLines, Bell, BusFront, ChevronRight, CircleHelp, CreditCard,
  Home as HomeIcon, ImagePlus, Landmark, ListChecks, LogOut, Mic, Send, ShieldCheck, Sparkles, Square,
  Store, UserRound, Volume2, VolumeX, X } from 'lucide-react'
import { ApiError, client, signIn, type Activity, type Control, type DemoTransaction, type Goal,
  type Language, type Permission, type Privacy, type Quote, type Session, type Task } from './api'
import { AskEntry, Brand, ContextPage, Home, PaymentPreview, Scanner, TransactionDetail, TransactionList, prompts } from './HomeViews'
import { agents, Conversation, FareApproval, Plan, Results, Specialists, Status, TaskList, Timeline } from './TaskViews'
import { LoanWorkspace } from './LoanViews'
import { useAndroidSpeech } from './voice'

type Screen = 'home' | 'tasks' | 'task' | 'activity' | 'privacy' | 'transactions' | 'transaction' | 'travel' | 'merchant' | 'scanner' | 'payment' | 'profile'
const emptyGoal: Goal = { text: '', language: 'en', evidence_id: null, transaction_id: null }
const finalStates: Task['state'][] = ['verified', 'pending', 'handoff', 'failed', 'cancelled']
const nav = [
  { id: 'home', title: 'Home', icon: HomeIcon },
  { id: 'tasks', title: 'Tasks', icon: ListChecks },
  { id: 'activity', title: 'Activity', icon: ActivityIcon },
  { id: 'privacy', title: 'Privacy', icon: ShieldCheck },
] as const

function LoginPage({ onSession }: { onSession: (session: Session) => void }) {
  const [account, setAccount] = useState('consumer')
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      onSession(await signIn(account, code))
    } catch (error) {
      setError((error as Error).message)
    } finally {
      setCode('')
      setBusy(false)
    }
  }

  return <div className="login-wrap">
    <header className="login-header"><Brand /><span className="sandbox-tag">Local sandbox</span></header>
    <main className="login-main">
      <section className="login-intro">
        <span className="square square-violet"><Sparkles size={26} /></span>
        <h1>Explore the mobile sandbox</h1>
        <p>Give Awaaz a goal, then follow each step as it checks demo records, compares options, and verifies results.</p>
        <p className="safety-note"><ShieldCheck size={18} /> Sandbox data and actions are simulated.</p>
      </section>
      <form className="panel login-form" onSubmit={submit}>
        <h2>Sign in to the sandbox</h2>
        <label htmlFor="account">Demo account</label>
        <select id="account" value={account} onChange={event => setAccount(event.target.value)}>
          <option value="consumer">Consumer</option>
          <option value="merchant">Merchant</option>
          <option value="consumer2">Consumer 2</option>
          <option value="merchant2">Merchant 2</option>
        </select>
        <label htmlFor="code">Sandbox access code</label>
        <input id="code" type="password" autoComplete="off" required maxLength={256}
          value={code} onChange={event => setCode(event.target.value)} />
        {error && <p className="notice error" role="alert">{error}</p>}
        <button className="button primary" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
    </main>
  </div>
}

export function MobileApp() {
  const [session, setSession] = useState<Session | null>(null)
  return session ? <Workspace key={session.token} session={session} signOut={() => setSession(null)} />
    : <LoginPage onSession={setSession} />
}

function Workspace({ session, signOut }: { session: Session; signOut: () => void }) {
  const api = useMemo(() => client(session.token), [session.token])
  const [screen, setScreen] = useState<Screen>('home')
  const [task, setTask] = useState<Task | null>(null)
  const [tasks, setTasks] = useState<Task[]>([])
  const [events, setEvents] = useState<Activity[]>([])
  const [privacy, setPrivacy] = useState<Privacy | null>(null)
  const [transactions, setTransactions] = useState<DemoTransaction[]>([])
  const [selectedTxn, setSelectedTxn] = useState<DemoTransaction | null>(null)
  const [draft, setDraft] = useState<Goal>(emptyGoal)
  const [composerOpen, setComposerOpen] = useState(false)
  const [composeError, setComposeError] = useState('')
  const [statusError, setStatusError] = useState('')
  const [screenError, setScreenError] = useState('')
  const [busy, setBusy] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [voiceOpen, setVoiceOpen] = useState(false)
  const [parentTaskId, setParentTaskId] = useState<string | null>(null)
  const { native, microphone, listening, listen, cancel: cancelSpeech, speak, stop: stopSpeech } = useAndroidSpeech()
  const inFlight = useRef(false)
  const requestKey = useRef<{ draft: string; key: string } | null>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  const main = useRef<HTMLElement>(null)
  const returnFocus = useRef<HTMLElement | null>(null)
  const taskId = task?.id
  const scanner = screen === 'scanner' || screen === 'payment'

  async function act(operation: () => Promise<void>, setError: (message: string) => void = setStatusError) {
    if (inFlight.current) return
    inFlight.current = true
    setBusy(true)
    setError('')
    try {
      await operation()
    } catch (error) {
      setError((error as Error).message)
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }

  const go = useCallback((destination: Screen) => {
    cancelSpeech()
    stopSpeech()
    setStatusError('')
    setScreenError('')
    setScreen(destination)
  }, [cancelSpeech, stopSpeech])

  const paymentPreview = useCallback(() => go('payment'), [go])

  function ask(text = '', transactionId: number | null = null) {
    stopSpeech()
    returnFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    setDraft({ ...emptyGoal, text, transaction_id: transactionId })
    setComposeError('')
    setVoiceOpen(false)
    setComposerOpen(true)
    setTask(null)
  }

  function closeComposer() {
    cancelSpeech()
    setComposerOpen(false)
  }

  function openTask(value: Task, parent: string | null = null) {
    setDraft(emptyGoal)
    setTask(value)
    setParentTaskId(parent)
    setVoiceOpen(false)
    go('task')
  }

  useEffect(() => {
    if (screen === 'task' && !taskId) return
    main.current?.focus()
  }, [screen, taskId])

  useEffect(() => {
    const element = dialog.current
    if (composerOpen && element && !element.open) {
      element.showModal()
    } else if (!composerOpen && element?.open) {
      element.close()
      if (screen !== 'task') returnFocus.current?.focus()
    }
  }, [composerOpen, screen])

  useEffect(() => {
    setEvents([])
    if (screen !== 'activity' && (screen !== 'task' || !taskId)) return
    let cancelled = false
    let timer = 0
    let cursor = 0
    const poll = async () => {
      try {
        const [page, current] = await Promise.all([
          api.activity(cursor, screen === 'task' ? taskId : undefined),
          screen === 'task' && taskId ? api.task(taskId) : Promise.resolve(null),
        ])
        if (cancelled) return
        if (current) setTask(previous => !previous || current.updated >= previous.updated ? current : previous)
        if (page.events.length) {
          cursor = page.next_cursor
          setEvents(old => [...old, ...page.events].slice(-300))
        }
        setScreenError('')
      } catch (error) {
        if (!cancelled) setScreenError((error as Error).message)
      } finally {
        if (!cancelled) timer = window.setTimeout(poll, 900)
      }
    }
    void poll()
    return () => { cancelled = true; window.clearTimeout(timer) }
  }, [api, screen, taskId])

  useEffect(() => {
    let cancelled = false
    async function load() {
      try {
        if (screen === 'tasks') {
          const result = await api.tasks()
          if (!cancelled) setTasks(result)
        } else if (screen === 'privacy') {
          const result = await api.privacy()
          if (!cancelled) setPrivacy(result)
        } else if (screen === 'transactions') {
          const result = await api.transactions()
          if (!cancelled) setTransactions(result)
        }
        if (!cancelled && ['tasks', 'privacy', 'transactions'].includes(screen)) setScreenError('')
      } catch (error) {
        if (!cancelled) setScreenError((error as Error).message)
      }
    }
    void load()
    return () => { cancelled = true }
  }, [api, screen, refresh])

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (listening) return
    const current = screen === 'task' && !composerOpen && task?.state === 'needs_input' ? task : null
    // A network retry reuses the key for this exact submission.
    const key = JSON.stringify(draft)
    if (requestKey.current?.draft !== key) requestKey.current = { draft: key, key: crypto.randomUUID() }
    const idempotencyKey = requestKey.current.key
    await act(async () => {
      const value = current ? await api.clarify(current.id, draft) : await api.create(draft, idempotencyKey)
      requestKey.current = null
      setComposerOpen(false)
      openTask(value, current ? parentTaskId : null)
    }, composerOpen ? setComposeError : setStatusError)
  }

  function useVoice(fixture: string) {
    void act(async () => {
      const sample = await api.voice(fixture)
      setDraft(value => ({ ...value, text: sample.transcript, language: sample.language }))
    }, composerOpen ? setComposeError : setStatusError)
  }

  function useMicrophone() {
    if (listening) {
      cancelSpeech()
      return
    }
    const showError = composerOpen ? setComposeError : setStatusError
    showError('')
    void listen(draft.language, transcript => setDraft(value => ({ ...value, text: transcript })), showError)
  }

  function image(file?: File) {
    if (!file) return
    void act(async () => {
      const evidence = await api.evidence(file)
      setDraft(value => ({ ...value, text: value.text || 'Review my demo payment screenshot', evidence_id: evidence.id }))
    }, composerOpen ? setComposeError : setStatusError)
  }

  function changePermission(permission: Permission) {
    void act(async () => {
      await api.permission(permission, !permission.expires)
      setPrivacy(await api.privacy())
    })
  }

  function control(action: Control) {
    if (task) void act(async () => setTask(await api.control(task.id, action)))
  }

  function approve(quote: Quote) {
    if (task) void act(async () => setTask(await api.approve(task.id, quote)))
  }

  function logout() {
    void act(async () => {
      try {
        await api.logout()
      } catch (error) {
        if (!(error instanceof ApiError) || error.status !== 401) throw error
      }
      signOut()
    })
  }

  const form = (label: string) => <form className="goal-form" onSubmit={submit}>
    <label htmlFor={`goal-${label}`}>{label === 'new' ? 'What would you like Awaaz to do?' : 'Add task details'}</label>
    <textarea id={`goal-${label}`} rows={3} maxLength={500} required value={draft.text} readOnly={listening}
      placeholder="Describe your demo goal" onChange={event => setDraft(value => ({ ...value, text: event.target.value }))} />
    <div className="compose-tools">
      <select aria-label="Goal language" value={draft.language} disabled={listening}
        onChange={event => setDraft(value => ({ ...value, language: event.target.value as Language }))}>
        <option value="en">English</option><option value="hi">हिन्दी</option><option value="mr">मराठी</option>
      </select>
      <button type="button" className={`icon-button ${listening ? 'voice-active' : ''}`}
        aria-label={listening ? 'Stop microphone' : 'Use microphone'} disabled={busy || !microphone}
        onClick={useMicrophone}>
        {listening ? <Square size={20} /> : <Mic size={21} />}
      </button>
      {session.role === 'consumer' && <>
        <button type="button" className="icon-button" aria-label="Demo voice samples" aria-expanded={voiceOpen}
          disabled={listening} onClick={() => setVoiceOpen(value => !value)}><AudioLines size={21} /></button>
        <label className="icon-button upload-button" title="Attach demo screenshot">
          <ImagePlus size={21} aria-hidden />
          <input type="file" accept="image/png,image/jpeg" aria-label="Attach demo screenshot" disabled={busy || listening}
            onChange={event => { image(event.target.files?.[0]); event.target.value = '' }} />
        </label>
      </>}
      <button className="button primary submit-goal" disabled={busy || listening || !draft.text.trim()}>
        <Send size={17} /> {label === 'new' ? 'Start task' : 'Send details'}
      </button>
    </div>
    <p className="input-note" role="status">{listening ? 'Listening in the selected language… Review the text before sending.'
      : microphone ? 'The microphone uses on-device speech recognition.'
      : native ? 'On-device speech recognition is unavailable. You can type your goal.'
      : 'Microphone input is available in the Android app on supported devices.'}</p>
    {draft.evidence_id && <div className="evidence-chip">Demo screenshot attached
      <button type="button" className="icon-button" aria-label="Remove screenshot"
        onClick={() => setDraft(value => ({ ...value, evidence_id: null }))}><X size={18} /></button>
    </div>}
    {voiceOpen && <div className="voice-samples">
      <p className="section-label">Simulated voice samples</p>
      {([
        ['voice_hindi_scn01', 'Use Hindi sample'],
        ['voice_marathi_scn02', 'Use Marathi sample'],
      ] as const).map(([fixture, title]) => <div key={fixture}>
        <audio controls preload="none" aria-label={title.replace('Use', 'Listen to')}
          src={`${import.meta.env.BASE_URL}demo-assets/${fixture}.ogg`} />
        <button className="button secondary" type="button" disabled={busy || listening} onClick={() => useVoice(fixture)}>{title}</button>
      </div>)}
    </div>}
  </form>

  const dashboard = screen === 'home' || screen === 'tasks' || screen === 'activity' || screen === 'privacy'
  const backTarget: Screen = screen === 'task' ? 'tasks' : screen === 'transaction' ? 'transactions' : screen === 'payment' ? 'scanner' : 'home'
  const activeNav = screen === 'task' ? 'tasks' : dashboard ? screen : 'home'
  const openSpecialist = (id: string) => void act(async () => openTask(await api.task(id), task?.id))
  const goBack = () => screen === 'task' && parentTaskId
    ? void act(async () => openTask(await api.task(parentTaskId)))
    : go(backTarget)

  return <div className="app-shell">
    <header className="top-bar">
      <div className="top-content">
        {dashboard ? <Brand /> : <button className="icon-button back-button" aria-label="Back"
          onClick={goBack}><ArrowLeft size={23} /></button>}
        <span className="sandbox-tag"><span /> Sandbox</span>
        {dashboard && <div className="top-actions">
          <button className="icon-button" aria-label="Notifications" onClick={() => go('activity')}><Bell size={20} /></button>
          <button className="icon-button" aria-label="Profile" onClick={() => go('profile')}><UserRound size={20} /></button>
        </div>}
      </div>
    </header>
    <main className="main-content" tabIndex={-1} ref={main}>
      {statusError && <div className="notice error" role="alert">{statusError}</div>}
      {screenError && <div className="notice error" role="alert">{screenError}
        {screen === 'transactions' ? <button className="button secondary" onClick={() => go('privacy')}>Open Privacy & Security</button>
          : ['tasks', 'privacy'].includes(screen) && <button className="button secondary" onClick={() => setRefresh(value => value + 1)}>Retry</button>}
      </div>}
      {screen === 'home' && <Home session={session} ask={ask} go={go} />}
      {screen === 'scanner' && <Scanner next={paymentPreview} />}
      {screen === 'payment' && <PaymentPreview done={() => go('home')} />}
      {screen === 'travel' && <ContextPage merchant={false} ask={ask} />}
      {screen === 'merchant' && <ContextPage merchant ask={ask} />}
      {screen === 'transactions' && <>
        <h1>Balance &amp; history</h1>
        <p className="muted">Demo transactions. Account balances are unavailable in this sandbox.</p>
        {!screenError && <TransactionList transactions={transactions} open={id => {
          setSelectedTxn(transactions.find(txn => txn.id === id) ?? null); go('transaction')
        }} />}
      </>}
      {screen === 'transaction' && selectedTxn && <TransactionDetail txn={selectedTxn} ask={ask} />}
      {screen === 'tasks' && <><h1>Tasks</h1><TaskList tasks={tasks} open={openTask} /></>}
      {screen === 'task' && task && <>
        <section className="task-header">
          <p className="section-label"><Sparkles size={15} /> Ask Awaaz AI</p>
          <div className="task-title"><h1>{agents[task.agent]}</h1><Status state={task.state} /></div>
          {task.execution && <p className="section-label">
            {task.execution.mode === 'groq' ? "Groq AI · " + task.execution.model : "Deterministic sandbox"}
          </p>}
          <Conversation task={task} />
          {native && <div className="read-aloud">
            <button className="button text-button" onClick={() => void act(async () => speak(task.message))} disabled={busy || listening}>
              <Volume2 size={18} /> Read update aloud
            </button>
            <button className="icon-button" aria-label="Stop reading aloud" onClick={stopSpeech}><VolumeX size={18} /></button>
          </div>}
          {task.agent !== 'master' && !finalStates.includes(task.state) && <div className="task-controls">
            {task.state === 'paused' || task.state === 'blocked'
              ? <button className="button secondary" disabled={busy} onClick={() => control('resume')}>Resume task</button>
              : <button className="button secondary" disabled={busy} onClick={() => control('pause')}>Pause task</button>}
            <button className="button secondary" disabled={busy} onClick={() => control('cancel')}>Cancel task</button>
          </div>}
          {task.agent === 'master' && !finalStates.includes(task.state) && <div className="task-controls">
            {task.children?.some(child => !finalStates.includes(child.state) && child.state !== 'paused') &&
              <button className="button secondary" disabled={busy} onClick={() => control('pause')}>Pause specialists</button>}
            {task.children?.some(child => child.state === 'paused' || child.state === 'blocked') &&
              <button className="button secondary" disabled={busy} onClick={() => control('resume')}>Resume specialists</button>}
            <button className="button secondary" disabled={busy} onClick={() => control('cancel')}>Cancel specialists</button>
          </div>}
          {task.state === 'blocked' && <button className="button text-button" onClick={() => go('privacy')}>Open Privacy & Security <ChevronRight size={16} /></button>}
          {task.state === 'needs_input' && task.agent !== 'loan' && task.agent !== 'master' && form('details')}
        </section>
        {task.agent === 'master' && <Specialists tasks={task.children ?? []} open={openSpecialist} busy={busy} />}
        {task.agent === 'loan' && <LoanWorkspace key={task.id} task={task} api={api} busy={busy} act={act} openPrivacy={() => go('privacy')} />}
        <FareApproval task={task} busy={busy} approve={approve} control={control} />
        <Results task={task} />
        <Plan task={task} />
        <section className="panel"><h2><ActivityIcon size={20} /> Task activity</h2><Timeline events={events} /></section>
      </>}
      {screen === 'activity' && <>
        <div className="page-heading"><h1>Agent Activity</h1><span className="live-tag"><span /> Backend events</span></div>
        <section className="panel"><Timeline events={events} /></section>
      </>}
      {screen === 'profile' && <section className="panel context-panel">
        <span className="square"><UserRound /></span>
        <h1>Demo profile</h1>
        <p>{session.role === 'merchant' ? 'Merchant' : 'Consumer'} account · {session.account}</p>
        <button className="button secondary" onClick={() => go('privacy')}><ShieldCheck size={18} /> Privacy &amp; Security</button>
        <button className="button secondary" disabled={busy} onClick={logout}><LogOut size={18} /> Sign out</button>
      </section>}
      {screen === 'privacy' && <>
        <h1>Privacy & Security</h1>
        <p className="muted">Permission grants expire after 30 minutes. You can revoke them at any time.</p>
        {privacy && <>
          <section className="panel privacy-pause">
            <div><h2>Agent access</h2><p>{privacy.paused ? 'Paused' : 'Active'} · {session.role === 'merchant' ? 'Merchant' : 'Consumer'} account</p></div>
            <button className="button secondary" disabled={busy} onClick={() => void act(async () => {
              await api.pause(!privacy.paused); setPrivacy(await api.privacy())
            })}>{privacy.paused ? 'Resume agent' : 'Pause agent'}</button>
          </section>
          <section className="panel">
            <h2><ShieldCheck size={20} /> Tool permissions</h2>
            <ul className="permissions">{privacy.permissions.map(permission => (
              <li key={permission.scope}>
                <div><strong>{permission.label}</strong>
                  <small>{permission.expires ? `Expires ${new Date(permission.expires).toLocaleTimeString()}` : 'Off'}</small></div>
                <button className={`button ${permission.expires ? 'secondary' : 'primary'}`} disabled={busy}
                  aria-label={`${permission.expires ? 'Revoke' : 'Grant'} ${permission.scope}`}
                  onClick={() => changePermission(permission)}>{permission.expires ? 'Revoke' : 'Grant'}</button>
              </li>
            ))}</ul>
          </section>
        </>}
      </>}
      {!scanner && screen !== 'task' && <AskEntry ask={() => ask()} />}
    </main>
    {!scanner && <>
      <nav className="bottom-nav" aria-label="Main navigation">
        <div>{nav.map(({ id, title, icon: Icon }) => <button key={id} aria-current={activeNav === id ? 'page' : undefined}
          onClick={() => go(id)}><Icon size={21} /><span>{title}</span></button>)}</div>
      </nav>
    </>}
    <dialog className="compose-sheet" ref={dialog} aria-labelledby="compose-title"
      onCancel={event => { event.preventDefault(); closeComposer() }}
      onClick={event => { if (event.target === dialog.current) closeComposer() }}>
      <div className="sheet-content">
        <div className="sheet-heading"><span className="square"><Sparkles size={22} /></span>
          <h2 id="compose-title">Ask Awaaz AI</h2>
          <button className="icon-button" aria-label="Close Ask Awaaz" onClick={closeComposer}><X size={22} /></button>
        </div>
        {draft.transaction_id !== null && <p className="context-note">{selectedTxn?.merchant} · {selectedTxn?.reference}</p>}
        {composeError && <p className="notice error" role="alert">{composeError}</p>}
        {form('new')}
        <div className="prompt-list">
          {(session.role === 'merchant' ? [
            { value: prompts.merchant, label: 'Review settlements', icon: Store },
          ] : [
            { value: prompts.payment, label: 'Resolve a payment', icon: CreditCard },
            { value: prompts.travel, label: 'Find a bus', icon: BusFront },
            { value: prompts.loan, label: 'Loans & documents', icon: Landmark },
          ]).concat({ value: prompts.support, label: 'Get support', icon: CircleHelp }).map(({ value, label, icon: Icon }) => (
            <button key={label} disabled={busy || listening} onClick={() => setDraft({ ...emptyGoal, text: value })}><Icon size={17} />{label}</button>
          ))}
        </div>
      </div>
    </dialog>
  </div>
}
