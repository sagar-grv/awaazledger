import { Check, ChevronRight, GitBranch, ListChecks, LockKeyhole, ReceiptText } from 'lucide-react'
import type { Activity, Control, Fields, Quote, Receipt, Task } from './api'
import { rupees } from './api'

export const agents = {
  payment: 'Payment dispute', travel: 'Travel booking', merchant: 'Merchant settlement',
  support: 'Support', loan: 'Loan application', master: 'Multi-agent plan', unclassified: 'New task',
}

export const states: Record<Task['state'], string> = {
  queued: 'In progress', needs_input: 'Needs details', awaiting_approval: 'Approval needed',
  paused: 'Paused', blocked: 'Blocked', failed: 'Failed', cancelled: 'Cancelled',
  verified: 'Verified', pending: 'Pending', handoff: 'Pending · handed off',
}

export function Status({ state }: { state: Task['state'] }) {
  return <span className={`status status-${state}`}>{states[state]}</span>
}

export function TaskList({ tasks, open }: { tasks: Task[]; open: (task: Task) => void }) {
  return tasks.length ? (
    <div className="item-list">
      {tasks.map(task => (
        <button className="list-item" key={task.id} onClick={() => open(task)}>
          <span className="square"><ListChecks size={19} /></span>
          <span className="item-copy"><strong>{agents[task.agent]}</strong><small>{task.message}</small></span>
          <Status state={task.state} />
          <ChevronRight size={18} className="list-arrow" aria-hidden />
        </button>
      ))}
    </div>
  ) : <div className="empty-state">Your demo tasks will appear here.</div>
}

export function Specialists({ tasks, open, busy }: { tasks: NonNullable<Task['children']>; open: (id: string) => void; busy: boolean }) {
  return <section className="panel">
    <h2><GitBranch size={20} /> Specialist tasks</h2>
    {tasks.length ? <div className="item-list">{tasks.map(task => <button className="list-item" key={task.id}
      disabled={busy} onClick={() => open(task.id)}>
      <span className="square"><ListChecks size={19} /></span>
      <span className="item-copy"><strong>{agents[task.agent]}</strong><small>{task.message}</small></span>
      <Status state={task.state} />
      <ChevronRight size={18} className="list-arrow" aria-hidden />
    </button>)}</div> : <div className="empty-state">Awaiting specialist tasks from the sandbox.</div>}
  </section>
}

export function Timeline({ events }: { events: Activity[] }) {
  return events.length ? (
    <ol className="timeline">
      {[...events].reverse().map(event => (
        <li key={event.id}>
          <span className={`timeline-dot ${event.data.decision === 'deny' ? 'dot-denied' : ''}`} />
          <div>
            <div className="event-meta">
              <span>{event.kind.replace(/_/g, ' ')}</span>
              <time dateTime={event.timestamp}>{new Date(event.timestamp).toLocaleTimeString()}</time>
            </div>
            <p>{event.summary}</p>
            {Object.keys(event.data).length > 0 && <details>
              <summary>Event details</summary>
              <pre>{JSON.stringify(event.data, null, 2)}</pre>
            </details>}
          </div>
        </li>
      ))}
    </ol>
  ) : <div className="empty-state">Activity will appear as the sandbox runs.</div>
}

export function Plan({ task }: { task: Task }) {
  return task.plan.length > 0 && (
    <section className="panel">
      <h2><ListChecks size={20} /> Plan & progress</h2>
      <ol className="steps">
        {task.plan.map((step, index) => (
          <li key={`${index}-${step}`} className={index === task.step ? 'step-current' : ''}
            aria-current={index === task.step ? 'step' : undefined}>
            <span className={index < task.step ? 'step-done' : ''}>
              {index < task.step ? <Check size={15} aria-label="Completed" /> : index + 1}
            </span>
            <span>{step}</span>
          </li>
        ))}
      </ol>
    </section>
  )
}

export function FareApproval({ task, busy, approve, control }: {
  task: Task; busy: boolean; approve: (quote: Quote) => void; control: (action: Control) => void;
}) {
  const quote = task.quote
  if (!quote) return null
  const option = task.options.find(item => item.quote.trip_id === quote.trip_id)
  return (
    <section className="panel quote">
      <p className="section-label"><LockKeyhole size={15} /> Approval required</p>
      <h2>Pune to Mumbai</h2>
      <div className="fare-title"><strong>{quote.operator}</strong><strong>{rupees(quote.fare_paise)}</strong></div>
      <p>{quote.date} · {option?.departure}–{option?.arrival} IST</p>
      <p>Boarding at {quote.boarding} · Demo passenger</p>
      {task.approval_expires && <p>Approval expires at {new Date(task.approval_expires).toLocaleTimeString()}</p>}
      {task.options.length > 1 && <details>
        <summary>Compared {task.options.length} available fares</summary>
        <ul className="fare-options">{task.options.map(item => <li key={item.quote.trip_id}>
          <span>{item.quote.operator} · {item.departure}</span><strong>{rupees(item.quote.fare_paise)}</strong>
        </li>)}</ul>
      </details>}
      <div className="actions">
        <button className="button primary" disabled={busy} onClick={() => approve(quote)}>Approve sandbox booking</button>
        <button className="button secondary" disabled={busy} onClick={() => control('decline')}>Decline</button>
      </div>
    </section>
  )
}

function ReceiptCard({ title, receipt }: { title: string; receipt: Receipt }) {
  return <div className="receipt">
    <span className="section-label">Simulated receipt</span>
    <h3>{title}</h3>
    <strong className="receipt-ref">{receipt.reference}</strong>
    <p>{receipt.status}{receipt.verified ? ' · Record verified' : ' · Verification pending'}</p>
    {receipt.evidence.operator && <p>{receipt.evidence.operator} · {receipt.evidence.date} · {receipt.evidence.boarding}</p>}
    {typeof receipt.evidence.fare_paise === 'number' && <p>{rupees(receipt.evidence.fare_paise)}</p>}
  </div>
}

function PaymentFacts({ payment }: { payment: Fields }) {
  return <dl className="fact-list">
    <div><dt>Transaction</dt><dd>{payment.transaction}</dd></div>
    <div><dt>Amount</dt><dd>{rupees(Number(payment.amount_paise))}</dd></div>
    <div><dt>Bank debit</dt><dd>{payment.debit_confirmed ? 'Confirmed' : 'Unconfirmed'}</dd></div>
    <div><dt>NPCI sandbox status</dt><dd>{payment.npci_status}</dd></div>
    <div><dt>Settlement</dt><dd>{payment.ledger_status}</dd></div>
    <div><dt>Reversal status</dt><dd>{payment.reversal_status === 'NONE' ? 'No reversal recorded' : payment.reversal_status}</dd></div>
  </dl>
}

export function Results({ task }: { task: Task }) {
  const result = task.result
  const settlement = result.settlement
  if (Object.keys(result).every(key => key === 'loan_application')) return null
  return <section className="panel">
    <h2><ReceiptText size={20} /> Results & receipts</h2>
    {result.payment && <PaymentFacts payment={result.payment} />}
    {result.travel_options && <ul className="fare-options" aria-label="Available sandbox fares">
      {result.travel_options.map(({ quote, departure, arrival }) => <li key={quote.trip_id}>
        <span>{quote.operator} <small>{quote.date} · {departure}–{arrival} IST · {quote.boarding}</small></span>
        <strong>{rupees(quote.fare_paise)}</strong>
      </li>)}
    </ul>}
    {settlement && <>
      <p className="muted">Sandbox business day · {settlement.date} IST</p>
      <dl className="fact-list">
        <div><dt>Payments</dt><dd>{rupees(settlement.payments_paise)}</dd></div>
        <div><dt>Settlement batches</dt><dd>{rupees(settlement.batches_paise)}</dd></div>
        <div><dt>Discrepancy</dt><dd>{rupees(settlement.discrepancy_paise)}</dd></div>
      </dl>
      <details>
        <summary>Source records</summary>
        <ul className="fare-options">{settlement.records.map(row => <li key={row.id}>
          <span>{row.kind === 'payment' ? 'Payment' : 'Settlement batch'} <small>{row.id}</small></span>
          <strong>{rupees(row.amount_paise)}</strong>
        </li>)}</ul>
      </details>
    </>}
    {result.case && <ReceiptCard title="Sandbox support case" receipt={result.case} />}
    {result.handoff && <ReceiptCard title="Sandbox review queue" receipt={result.handoff} />}
    {result.booking && <ReceiptCard title="Sandbox bus booking" receipt={result.booking} />}
  </section>
}

export function Conversation({ task }: { task: Task }) {
  const { amount_paise: amount, route, budget_paise: budget, date } = task.intent
  const goal = {
    payment: amount ? `Check my ${rupees(amount)} demo payment.` : 'Review my demo payment.',
    travel: route && budget && date ? `Find a bus from ${route} under ${rupees(budget)} on ${date}.` : 'Find a sandbox bus.',
    merchant: date ? `Review my demo settlements for ${date}.` : 'Review my demo settlements.',
    support: 'Open a sandbox support case.',
    loan: amount ? `Explore a ${rupees(amount)} sandbox loan.` : 'Explore a sandbox loan.',
    master: 'Coordinate my demo goals.',
    unclassified: 'Describe a demo task.',
  }[task.agent]
  return <div className="conversation">
    <div className="goal-message"><span className="section-label">Your goal</span><p>{goal}</p></div>
    <div className="agent-message"><span className="section-label">Awaaz</span><p role="status">{task.message}</p></div>
  </div>
}
