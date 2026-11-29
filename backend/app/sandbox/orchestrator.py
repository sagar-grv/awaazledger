"""Run one durable goal step per transaction and verify every reported outcome."""

import logging

from sqlalchemy.exc import OperationalError

from app.sandbox.contracts import (
    CaseInput, PaymentSearch, Quote, ReceiptLookup, RecordLookup, SettlementSearch,
    TravelSearch, action_digest,
)
from app.sandbox.store import Approval, SandboxStore, Task, record
from app.sandbox.tools import CapacityExceeded, Denied, InvalidResult, QuoteChanged, SandboxTools, ToolGate

PLANS = {
    "payment": ["Find your transaction", "Reconcile three ledgers", "Assess risk and policy", "File a sandbox case",
                "Verify case status", "Queue pending case for review", "Verify the handoff"],
    "travel": ["Compare available fares", "Book after your approval", "Verify the booking"],
    "merchant": ["Compare payments and settlements", "File a reconciliation case", "Verify case status"],
    "support": ["File a sandbox support case", "Verify case status"],
}
logger = logging.getLogger(__name__)
TERMINAL = {"verified", "pending", "handoff", "failed", "cancelled"}


class GoalOrchestrator:
    def __init__(self, store: SandboxStore):
        self.store = store

    def tick(self) -> bool:
        with self.store.write() as db:
            now = self.store.clock()
            task = db.query(Task).filter(
                Task.state == "queued", Task.run_after <= now,
            ).order_by(Task.run_after, Task.id).first()
            if task is None:
                return False

            gate = ToolGate(db, task, self.store.clock)
            # Roll back partial tool work while preserving redacted failure events.
            try:
                with db.begin_nested():
                    Workflow(gate).advance()
            except Denied as error:
                task.state, task.message = "blocked", str(error)
            except QuoteChanged as error:
                approval = db.get(Approval, task.id)
                if approval is not None:
                    db.delete(approval)
                task.context = {}
                task.step = 0
                task.attempts = 0
                task.message = str(error)
                gate.add_event("replan", str(error), plan=task.plan)
            except (OperationalError, TimeoutError):
                task.attempts += 1
                if task.attempts <= 2:
                    task.run_after = now + 2 ** (task.attempts - 1)
                    task.message = "A temporary tool failure occurred. Retrying."
                    gate.add_event("retry", task.message, attempt=task.attempts, retry_after_seconds=task.run_after - now)
                else:
                    task.state, task.message = "failed", "Tool retries were exhausted."
            except (InvalidResult, CapacityExceeded) as error:
                task.state, task.message = "failed", str(error)
            except Exception as error:
                logger.error("Sandbox step failed with %s.", type(error).__name__)
                task.state, task.message = "failed", "The sandbox could not safely finish this step."
            else:
                task.attempts = 0
                task.run_after = now

            task.calls = gate.calls
            task.updated = self.store.clock()
            for kind, summary, data in gate.events:
                record(db, task.owner, task.updated, kind, summary, task=task, data=data)
            if task.state in TERMINAL or task.state in {"blocked", "needs_input"}:
                record(db, task.owner, task.updated, "task_state", task.message, task=task, data={"state": task.state})
            return True


class Workflow:
    def __init__(self, gate: ToolGate):
        self.gate = gate
        self.invoke = gate.invoke
        self.task = gate.task
        self.tools = SandboxTools(gate)

    def advance(self):
        stages = {
            "payment": (self.find_payment, self.reconcile_payment, self.assess_payment, self.file_case,
                        self.verify_case, self.file_handoff, self.verify_handoff),
            "travel": (self.compare_travel, self.book_travel, self.verify_booking),
            "merchant": (self.reconcile_merchant, self.file_case, self.verify_case),
            "support": (self.file_case, self.verify_case),
        }
        stages[self.task.agent][self.task.step]()
        if self.task.state not in {"needs_input", "blocked"}:
            self.task.step += 1
        if self.task.state == "queued":
            self.task.message = self.task.plan[self.task.step]

    def save(self, **values):
        self.task.context = {**self.task.context, **values}

    def finish(self, state: str, message: str, **result):
        self.task.state = state
        self.task.message = message
        self.task.result = {**self.task.result, **result}
        self.gate.add_event("verification", message, state=state)

    def find_payment(self):
        args = PaymentSearch.model_validate(self.task.request)
        result = self.invoke("payment.search", args, self.tools.search_payment)
        if result["matches"] != 1:
            self.task.state = "needs_input" if result["matches"] else "pending"
            self.task.message = (
                "More than one demo transaction matches. Enter its UTR."
                if result["matches"] else "No matching demo transaction was found in this account."
            )
            return
        self.save(transaction=result["transaction"])

    def reconcile_payment(self):
        args = RecordLookup(record_id=self.task.context["transaction"]["id"])
        self.save(facts=self.invoke("payment.reconcile", args, self.tools.reconcile_payment))

    def assess_payment(self):
        txn = self.task.context["transaction"]
        facts = self.task.context["facts"]
        args = RecordLookup(record_id=txn["id"])
        decision = self.invoke("payment.assess", args, lambda value: self.tools.assess_payment(value, facts))
        evidence = {
            "amount_paise": txn["amount_paise"], "transaction": txn["reference"],
            "debit_confirmed": bool(facts["cbs_debited"]), "bank_record_found": bool(facts["cbs_found"]),
            "npci_status": facts["npcI_status"] or "UNKNOWN", "ledger_status": facts["paytm_settlement_status"] or "UNKNOWN",
            "beneficiary_credited": bool(facts["beneficiary_credited"]), "risk": decision["risk_level"],
            "reversal_status": facts["reversal_status"] or "UNKNOWN",
        }
        self.save(case_evidence=evidence)
        if not decision["safe_to_file"]:
            self.finish("pending", "The policy review requires clarification before a case can be filed.", payment=evidence)
        elif evidence["reversal_status"] == "COMPLETED":
            self.finish("verified", "The demo bank record confirms a completed reversal.", payment=evidence)
        elif facts["ghost_success"]:
            self.finish("verified", "The sandbox ledgers confirm the merchant received the payment.", payment=evidence)

    def compare_travel(self):
        args = TravelSearch.model_validate({key: self.task.request[key] for key in ("date", "budget_paise")})
        result = self.invoke("travel.compare", args, self.tools.compare_travel)
        if not result["options"]:
            self.task.state, self.task.message = "pending", "No available sandbox fare matched the budget."
            return
        quote = Quote.model_validate(result["options"][0]["quote"])
        current = self.gate.db.get(Approval, self.task.id)
        if current is not None:
            self.gate.db.delete(current)
            self.gate.db.flush()
        expires = self.gate.clock() + 300
        self.gate.db.add(Approval(
            task_id=self.task.id, digest=action_digest(self.task.id, self.task.owner, quote), expires=expires,
        ))
        self.save(quote=quote.model_dump(mode="json"), options=result["options"], approval_expires=expires)
        self.task.state = "awaiting_approval"
        self.task.message = "Review the lowest available fare before approving the sandbox booking."
        self.gate.add_event("approval", self.task.message, status="requested", fare_paise=quote.fare_paise)

    def book_travel(self):
        quote = Quote.model_validate(self.task.context["quote"])
        receipt = self.invoke("travel.book", quote, self.tools.book_travel)
        self.save(booking_reference=receipt["reference"])
        self.task.result = {"booking": {**receipt, "verified": False}}

    def verify_booking(self):
        args = ReceiptLookup(reference=self.task.context["booking_reference"])
        receipt = self.invoke("travel.verify", args, lambda value: self.tools.verify(value, booking=True))
        self.finish("verified", "Sandbox booking verified.", booking=receipt)

    def reconcile_merchant(self):
        search = SettlementSearch.model_validate(self.task.request)
        report = self.invoke("merchant.reconcile", search, self.tools.reconcile_settlements)
        self.save(settlement=report)
        if not report["count"]:
            self.task.state, self.task.message = "pending", "No sandbox settlement records were found for that date."
        elif not report["discrepancy_paise"]:
            self.finish("verified", "Sandbox payments match settlement batches.", settlement=report)

    def file_case(self):
        if self.task.agent == "payment":
            args = CaseInput(kind="payment_case", action_key=str(self.task.context["transaction"]["id"]),
                             evidence=self.task.context["case_evidence"])
        elif self.task.agent == "merchant":
            settlement = self.task.context["settlement"]
            args = CaseInput(kind="settlement_case", action_key=settlement["date"],
                             evidence={key: settlement[key] for key in ("date", "payments_paise", "batches_paise",
                                                                        "discrepancy_paise")})
        else:
            args = CaseInput(kind="support_case", action_key=self.task.request_digest,
                             evidence={"category": "General demo support"})
        receipt = self.invoke("support.file", args, self.tools.file)
        self.save(case_reference=receipt["reference"])
        disclosure = {"case": {**receipt, "verified": False}}
        if self.task.agent == "merchant":
            disclosure["settlement"] = self.task.context["settlement"]
        self.task.result = disclosure

    def verify_case(self):
        args = ReceiptLookup(reference=self.task.context["case_reference"])
        case = self.invoke("support.verify", args, self.tools.verify)
        self.task.result = {**self.task.result, "case": case}
        if self.task.agent == "payment":
            self.task.result = {**self.task.result, "payment": self.task.context["case_evidence"]}
            self.gate.add_event("verification", "Sandbox dispute case is pending.", reference=case["reference"], status=case["status"])
        elif self.task.agent == "merchant":
            self.finish("pending", "Sandbox reconciliation case filed and pending.", settlement=self.task.context["settlement"])
        else:
            self.finish("pending", "Sandbox support case filed and pending.")

    def file_handoff(self):
        reference = self.task.context["case_reference"]
        args = CaseInput(kind="handoff", action_key=reference,
                         evidence={**self.task.context["case_evidence"], "case_reference": reference})
        self.save(handoff_reference=self.invoke("support.file", args, self.tools.file)["reference"])

    def verify_handoff(self):
        args = ReceiptLookup(reference=self.task.context["handoff_reference"])
        handoff = self.invoke("support.verify", args, self.tools.verify)
        self.finish("handoff", "Sandbox dispute case is pending and queued for review.", handoff=handoff)
