import { useEffect, useState, type FormEvent } from 'react'
import { FileUp, Landmark, LockKeyhole, ReceiptText } from 'lucide-react'
import { ApiError, rupees, type Client, type LoanWorkspaceData, type Task } from './api'

const editableStates: Task['state'][] = ['needs_input', 'awaiting_approval']
const percentage = (basisPoints: number) => `${basisPoints / 100}%`

export function LoanWorkspace({ task, api, busy, act, openPrivacy }: {
  task: Task; api: Client; busy: boolean; openPrivacy: () => void
  act: (operation: () => Promise<void>, showError?: (message: string) => void) => Promise<void>
}) {
  const [workspace, setWorkspace] = useState<LoanWorkspaceData | null>(null)
  const [loadError, setLoadError] = useState<ApiError | null>(null)
  const [error, setError] = useState('')
  const [reload, setReload] = useState(0)
  const [productId, setProductId] = useState('')
  const [amount, setAmount] = useState('')
  const [term, setTerm] = useState(0)
  const [consent, setConsent] = useState(false)
  const editable = editableStates.includes(task.state)

  function apply(data: LoanWorkspaceData) {
    setWorkspace(data)
    setProductId(data.draft.product_id)
    setAmount(data.draft.amount_paise ? String(data.draft.amount_paise / 100) : '')
    setTerm(data.draft.tenure_months)
    setConsent(false)
  }

  useEffect(() => {
    if (!editable) return
    let active = true
    setLoadError(null)
    void api.loan(task.id).then(data => {
      if (active) apply(data)
    }).catch((error: ApiError) => {
      if (active) setLoadError(error)
    })
    return () => { active = false }
  }, [api, task.id, editable, reload])

  function perform(operation: () => Promise<LoanWorkspaceData>, keepEdits = false) {
    void act(async () => {
      const data = await operation()
      if (keepEdits) {
        setWorkspace(data)
        setConsent(false)
      } else {
        apply(data)
      }
    }, setError)
  }

  const quote = workspace?.review
  const product = workspace?.products.find(item => item.id === productId)
  const amountPaise = Math.round(Number(amount) * 100)
  const dirty = !workspace || workspace.draft.product_id !== productId ||
    workspace.draft.amount_paise !== amountPaise || workspace.draft.tenure_months !== term
  const currentReview = Boolean(quote) && !dirty && task.state === 'awaiting_approval'

  function updateDraft(event: FormEvent) {
    event.preventDefault()
    if (!product || !editable || !amount || !term) return
    perform(() => api.loanDraft(task.id, { product_id: product.id, amount_paise: amountPaise, tenure_months: term }))
  }

  function uploadSample(fixture: string) {
    perform(async () => api.loanDocument(task.id, await api.loanFixture(task.id, fixture)), true)
  }

  if (loadError) return <section className="panel">
    <h2><Landmark size={20} /> Demo loan application</h2>
    <p className="notice error" role="alert">{loadError.message}</p>
    <div className="actions">
      {loadError.status === 403 && <button className="button secondary" onClick={openPrivacy}>Open Privacy &amp; Security</button>}
      <button className="button secondary" onClick={() => setReload(count => count + 1)}>Reload loan application</button>
    </div>
  </section>

  const application = workspace?.application ?? task.result.loan_application
  if (application) return <section className="panel">
    <h2><ReceiptText size={20} /> Sandbox application receipt</h2>
    <div className="receipt">
      <strong className="receipt-ref">{application.reference}</strong>
      <p>Submitted to the sandbox · Reference verified</p>
    </div>
  </section>

  if (!editable) return null
  if (!workspace) return <p className="muted" role="status">Loading demo loan application…</p>

  return <>
    <section className="panel">
      <h2><Landmark size={20} /> Demo loan products</h2>
      <form className="loan-form" onSubmit={updateDraft}>
        <label>Demo loan product
          <select value={productId} disabled={busy} required onChange={event => {
            const selected = workspace.products.find(item => item.id === event.target.value)
            setProductId(event.target.value)
            setTerm(selected?.tenure_options[0] ?? 0)
            setConsent(false)
          }}>
            <option value="" disabled>Select a product</option>
            {workspace.products.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </label>
        {product && <>
          <dl className="fact-list">
            <div><dt>Annual interest</dt><dd>{percentage(product.annual_rate_bps)}</dd></div>
            <div><dt>Origination fee</dt><dd>{percentage(product.origination_fee_bps)}</dd></div>
            <div><dt>Amount range</dt><dd>{rupees(product.min_amount_paise)}–{rupees(product.max_amount_paise)}</dd></div>
            <div><dt>Minimum monthly income</dt><dd>{rupees(product.minimum_monthly_income_paise)}</dd></div>
          </dl>
          <details>
            <summary>Eligibility and required documents</summary>
            <ul className="loan-required">{[...product.eligibility, ...product.required_documents].map(item => <li key={item}>{item}</li>)}</ul>
          </details>
          <div className="loan-fields">
            <label>Amount (₹)
              <input type="number" inputMode="decimal" required min={product.min_amount_paise / 100} max={product.max_amount_paise / 100}
                step=".01" disabled={busy} value={amount} onChange={event => {
                  setAmount(event.target.value)
                  setConsent(false)
                }} />
            </label>
            <label>Repayment term
              <select value={term} disabled={busy} required onChange={event => {
                setTerm(Number(event.target.value))
                setConsent(false)
              }}>
                <option value={0} disabled>Choose term</option>
                {product.tenure_options.map(months => <option key={months} value={months}>{months} months</option>)}
              </select>
            </label>
          </div>
          <button className="button secondary" disabled={busy || !dirty}>Save loan details</button>
        </>}
      </form>
    </section>

    <section className="panel">
      <h2><FileUp size={20} /> Synthetic income document</h2>
      <p className="muted">Use a supplied demo PNG. Real ID or income documents are prohibited.</p>
      <div className="actions">
        {workspace.fixtures.map(fixture => <button key={fixture.id} className="button secondary" disabled={busy}
          onClick={() => uploadSample(fixture.id)}>Upload {fixture.label}</button>)}
        <label className="button secondary upload-button loan-upload">
          Choose synthetic PNG
          <input type="file" accept="image/png" aria-label="Choose synthetic PNG" disabled={busy}
            onChange={event => {
              const file = event.target.files?.[0]
              if (file) perform(() => api.loanDocument(task.id, file), true)
              event.target.value = ''
            }} />
        </label>
      </div>
      {workspace.document && <div className="receipt">
        <h3>Prefilled from {workspace.document.source === 'local_ocr' ? 'local OCR' : 'verified demo fixture'}</h3>
        <dl className="fact-list">
          <div><dt>Demo applicant</dt><dd>{workspace.document.applicant}</dd></div>
          <div><dt>Monthly income</dt><dd>{rupees(workspace.document.monthly_income_paise)}</dd></div>
        </dl>
      </div>}
      {workspace.missing.length > 0 && <ul className="loan-required">
        {workspace.missing.map(item => <li key={item}>{item}</li>)}
      </ul>}
      {error && <p className="notice error" role="alert">{error}</p>}
    </section>

    {quote && !dirty && <section className="panel quote" aria-labelledby="loan-review">
      <h2 id="loan-review"><LockKeyhole size={19} /> Review sandbox loan application</h2>
      <dl className="fact-list">
        <div><dt>Demo product</dt><dd>{quote.product_name}</dd></div>
        <div><dt>Applicant</dt><dd>{quote.applicant}</dd></div>
        <div><dt>Monthly income</dt><dd>{rupees(quote.monthly_income_paise)}</dd></div>
        <div><dt>Loan amount</dt><dd>{rupees(quote.amount_paise)}</dd></div>
        <div><dt>Repayment term</dt><dd>{quote.tenure_months} months</dd></div>
        <div><dt>Annual interest</dt><dd>{percentage(quote.annual_rate_bps)}</dd></div>
        <div><dt>Monthly EMI</dt><dd>{rupees(quote.emi_paise)}</dd></div>
        <div><dt>Fee</dt><dd>{rupees(quote.fee_paise)}</dd></div>
        <div><dt>Total repayment</dt><dd>{rupees(quote.total_repayment_paise)}</dd></div>
      </dl>
      <label className="loan-check">
        <input type="checkbox" checked={consent} disabled={busy || !currentReview}
          onChange={event => setConsent(event.target.checked)} />
        <span>I reviewed these demo details and consent to a simulated submission.</span>
      </label>
      <div className="actions">
        <button className="button primary" disabled={busy || !consent || !currentReview}
          onClick={() => perform(() => api.approveLoan(task.id, quote.id))}>Approve sandbox submission</button>
      </div>
    </section>}
  </>
}
