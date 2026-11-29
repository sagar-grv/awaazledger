import { useEffect, useRef, useState } from 'react'
import { ArrowRight, ArrowUpRight, BusFront, ChevronRight, CircleHelp, CreditCard, Landmark,
  LockKeyhole, ReceiptText, ScanLine, Smartphone, Sparkles, Store, Wallet } from 'lucide-react'
import { rupees, type DemoTransaction, type Session } from './api'

export const prompts = {
  payment: 'Resolve my ₹2,000 failed payment',
  travel: 'Find a Pune–Mumbai bus tomorrow under ₹800',
  merchant: "Yesterday’s settlements don’t match payments",
  loan: 'Help me apply for a ₹2 lakh business loan',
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
    <div className="wallet-heading">
      <h1>{merchant ? 'Merchant overview' : 'Your demo wallet'}</h1>
      <p>Independent concept demo · Simulated records</p>
    </div>
    {merchant ? <section className="wallet-section" aria-labelledby="merchant-tools">
      <h2 id="merchant-tools">Merchant tools</h2>
      <button className="scan-tile" onClick={() => go('merchant')}>
        <span className="scan-icon"><Store size={27} /></span>
        <span><strong>Settlements</strong><small>Compare payments and batches</small></span>
        <ArrowRight size={20} />
      </button>
      <Service icon={<CircleHelp />} title="Support" subtitle="Open a demo case" onClick={() => ask(prompts.support)} />
    </section> : <>
      <section className="wallet-section" aria-labelledby="upi-services">
        <h2 id="upi-services">UPI money transfer</h2>
        <button className="scan-tile" aria-label="Scan & Pay" onClick={() => go('scanner')}>
          <span className="scan-icon"><ScanLine size={29} /></span>
          <span><strong>Scan &amp; Pay</strong><small>Open the sandbox QR scanner</small></span>
          <ArrowRight size={20} />
        </button>
        <div className="service-grid">
          <Service icon={<Wallet />} title="Balance & history" subtitle="Demo transactions" onClick={() => go('transactions')} />
          <Service icon={<ArrowUpRight />} title="Send money" />
        </div>
      </section>
      <section className="wallet-section" aria-labelledby="daily-services">
        <h2 id="daily-services">Travel, bills &amp; finance</h2>
        <div className="service-grid">
          <Service icon={<BusFront />} title="Bus travel" subtitle="Search demo routes" onClick={() => go('travel')} />
          <Service icon={<Landmark />} title="Loans" subtitle="Explore demo products" onClick={() => ask(prompts.loan)} />
          <Service icon={<Smartphone />} title="Mobile recharge" />
          <Service icon={<ReceiptText />} title="Bill payments" />
        </div>
      </section>
    </>}
  </>
}

function Service({ icon, title, subtitle = 'Demo unavailable', onClick }: {
  icon: React.ReactNode; title: string; subtitle?: string; onClick?: () => void;
}) {
  const content = <>
    <span className="square">{icon}</span>
    <span><strong>{title}</strong><small>{subtitle}</small></span>
  </>
  return onClick ? <button className="service" onClick={onClick}>{content}</button>
    : <div className="service service-unavailable">{content}</div>
}

export function AskEntry({ ask }: { ask: () => void }) {
  return <button className="ask-entry" onClick={ask} aria-label="Ask Awaaz">
    <span className="square"><Sparkles size={21} /></span>
    <span><strong>Ask Awaaz AI</strong><small>Get help with a demo task</small></span>
    <ChevronRight size={20} aria-hidden />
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
