import { useEffect, useRef, useState } from 'react'
import { ArrowRight, ArrowUpRight, BusFront, ChevronRight, CircleHelp, CreditCard, LockKeyhole,
  ScanLine, ShieldCheck, Sparkles, Store } from 'lucide-react'
import { rupees, type DemoTransaction, type Session } from './api'

export const prompts = {
  payment: 'Resolve my ₹2,000 failed payment',
  travel: 'Find a Pune–Mumbai bus tomorrow under ₹800',
  merchant: "Yesterday’s settlements don’t match payments",
  support: 'Open a sandbox support case',
}

export function Brand() {
  return <div className="brand">
    <span className="brand-symbol" aria-hidden><span /><span /><span /><span /><span /></span>
    <span>Awaaz<span className="brand-ledger">Ledger</span></span>
  </div>
}

export function Home({ session, ask, go }: {
  session: Session; ask: (text?: string) => void; go: (screen: 'scanner' | 'transactions' | 'travel' | 'merchant') => void;
}) {
  const merchant = session.role === 'merchant'
  return <>
    <section className="hero">
      <div>
        <p className="section-label">{merchant ? 'Merchant workspace' : 'Consumer workspace'}</p>
        <h1>{merchant ? 'Merchant overview' : 'Your demo wallet'}</h1>
        <p>{merchant ? 'Compare your payments and settlement records.' : 'Explore demo payments and travel in one place.'}</p>
      </div>
      <button className="button hero-button" onClick={() => go(merchant ? 'merchant' : 'scanner')}>
        {merchant ? <Store size={20} /> : <ScanLine size={21} />}
        {merchant ? 'Settlements' : 'Scan & Pay'}
        <ArrowRight size={17} />
      </button>
      <div className="hero-rings" aria-hidden />
    </section>
    <section className="quick-section">
      <h2>{merchant ? 'Merchant tools' : 'Quick access'}</h2>
      <div className="quick-grid">
        {merchant ? <>
          <Quick icon={<Store />} title="Settlements" subtitle="Payments and batches" onClick={() => go('merchant')} />
          <Quick icon={<CircleHelp />} title="Support" subtitle="Open a demo case" onClick={() => ask(prompts.support)} />
        </> : <>
          <Quick icon={<CreditCard />} title="Transactions" subtitle="Browse demo records" onClick={() => go('transactions')} />
          <Quick icon={<BusFront />} title="Bus travel" subtitle="Search demo routes" onClick={() => go('travel')} />
        </>}
      </div>
    </section>
    <section className="aw-card">
      <span className="square square-violet"><Sparkles size={22} /></span>
      <div>
        <h2>Ask Awaaz</h2>
        <p>{merchant ? 'Start a settlement review with one goal.' : 'Resolve a payment issue or find a bus with one goal.'}</p>
      </div>
      <button className="icon-button arrow-button" aria-label="Start an Ask Awaaz task"
        onClick={() => ask(merchant ? prompts.merchant : '')}><ArrowUpRight size={23} /></button>
    </section>
    <p className="safety-note"><ShieldCheck size={17} /> Sandbox records and actions are simulated.</p>
  </>
}

function Quick({ icon, title, subtitle, onClick }: {
  icon: React.ReactNode; title: string; subtitle: string; onClick: () => void;
}) {
  return <button className="quick-card" onClick={onClick}>
    <span className="square">{icon}</span>
    <strong>{title}</strong>
    <small>{subtitle}</small>
    <ChevronRight size={17} className="quick-arrow" aria-hidden />
  </button>
}

export function ContextPage({ merchant, ask }: { merchant: boolean; ask: (text: string) => void }) {
  return <section className="panel context-panel">
    <span className="square">{merchant ? <Store /> : <BusFront />}</span>
    <h1>{merchant ? 'Settlements' : 'Bus travel'}</h1>
    <p>{merchant ? 'Run a reconciliation for a completed business day.' : 'Search the Pune to Mumbai sandbox inventory and review fares before booking.'}</p>
    <button className="button primary" onClick={() => ask(merchant ? prompts.merchant : prompts.travel)}>
      <Sparkles size={18} /> {merchant ? 'Review yesterday’s settlements' : 'Find a sandbox bus'}
    </button>
  </section>
}

export function TransactionList({ transactions, open }: { transactions: DemoTransaction[]; open: (id: number) => void }) {
  return transactions.length ? <div className="item-list">
    {transactions.map(txn => (
      <button className="list-item" key={txn.id} onClick={() => open(txn.id)}>
        <span className="square"><CreditCard size={19} /></span>
        <span className="item-copy"><strong>{txn.merchant}</strong><small>{txn.reference} · {txn.status}</small></span>
        <strong>{rupees(txn.amount_paise)}</strong><ChevronRight size={18} aria-hidden />
      </button>
    ))}
  </div> : <div className="empty-state">No demo transactions to show.</div>
}

export function TransactionDetail({ txn, ask }: { txn: DemoTransaction; ask: (text: string, id: number) => void }) {
  return <section className="panel context-panel">
    <span className="square"><CreditCard /></span>
    <h1>{rupees(txn.amount_paise)}</h1>
    <p>{txn.merchant} · {txn.reference}</p>
    <p>Sandbox transaction status · {txn.status}</p>
    <button className="button primary" onClick={() => ask(`Review my ${rupees(txn.amount_paise)} demo payment`, txn.id)}>
      <Sparkles size={18} /> Ask about this payment
    </button>
  </section>
}

type ScannerWindow = Window & {
  BarcodeDetector?: new (options: { formats: string[] }) => {
    detect: (source: HTMLVideoElement) => Promise<{ rawValue: string }[]>
  }
}

export function Scanner({ next }: { next: () => void }) {
  const video = useRef<HTMLVideoElement>(null)
  const [cameraOn, setCameraOn] = useState(false)
  const [message, setMessage] = useState('')
  useEffect(() => {
    if (!cameraOn) return
    const Detector = (window as ScannerWindow).BarcodeDetector
    if (!Detector || !navigator.mediaDevices?.getUserMedia) {
      setMessage('Camera scanning is unavailable here. Open the sandbox QR sample below.')
      return
    }
    let stream: MediaStream | undefined
    let timer: number | undefined
    let active = true
    const detector = new Detector({ formats: ['qr_code'] })
    const scan = async () => {
      if (!active || !video.current) return
      if (video.current.readyState >= 2) {
        const results = await detector.detect(video.current).catch(() => [])
        if (!active) return
        if (results.some(result => result.rawValue === 'awaaz-demo:store')) {
          next()
          return
        }
        if (results.length) setMessage('This scanner accepts only the AwaazLedger sandbox QR.')
      }
      timer = window.setTimeout(scan, 250)
    }
    navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } }).then(value => {
      if (!active || !video.current) {
        value.getTracks().forEach(track => track.stop())
        return
      }
      stream = value
      video.current.srcObject = value
      void video.current.play().then(scan).catch(() => setMessage('Could not start the camera preview.'))
    }).catch(() => {
      if (active) setMessage('Camera access is unavailable. Open the sandbox QR sample below.')
    })
    return () => {
      active = false
      window.clearTimeout(timer)
      stream?.getTracks().forEach(track => track.stop())
    }
  }, [cameraOn, next])

  return <section className="panel scanner">
    <h1>Scan & Pay</h1>
    <p className="muted">Sandbox QR preview</p>
    <div className="scan-frame">
      <video ref={video} muted playsInline aria-label="Camera preview" />
      <ScanLine size={40} aria-hidden />
    </div>
    {message && <p role="status">{message}</p>}
    <button className="button primary" disabled={cameraOn} onClick={() => setCameraOn(true)}>Open camera</button>
    <button className="button secondary" onClick={next}>Open sandbox QR sample</button>
  </section>
}

export function PaymentPreview({ done }: { done: () => void }) {
  return <section className="panel context-panel">
    <span className="square"><LockKeyhole /></span>
    <p className="section-label">Sandbox payment authentication</p>
    <h1>Demo Store</h1>
    <p>The sandbox QR opens this preview. Payments and PIN entry are disabled.</p>
    <button className="button primary" onClick={done}>Close payment preview</button>
  </section>
}
