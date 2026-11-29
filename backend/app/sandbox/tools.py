"""Scoped, typed tools backed exclusively by local synthetic data."""

from collections.abc import Callable
from dataclasses import dataclass
from hmac import compare_digest
from time import monotonic
from typing import Any, TypeVar
from uuid import uuid4

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agent.action_dispatcher import ActionDispatcher
from app.agent.policy_engine import PolicyEngine
from app.agent.risk_engine import RiskEngine
from app.models.transaction import Transaction
from app.sandbox.contracts import (
    CaseInput, PaymentSearch, Quote, ReceiptLookup, RecordLookup, SettlementSearch,
    TravelSearch, action_digest,
)
from app.sandbox.store import (
    ACCOUNTS, ROLES, AccessSession, Approval, Bus, Grant, Identity, SandboxAction,
    SettlementLine, Task, fingerprint,
)
from app.services.reconciliation_service import ReconciliationService

MAX_CALLS = 12


@dataclass(frozen=True)
class Tool:
    agent: str
    scope: str
    schema: type[BaseModel]


PAYMENT_LOOKUP = Tool("payment", "transaction.read", RecordLookup)
TOOLS = {
    "payment.search": Tool("payment", "transaction.read", PaymentSearch),
    "payment.reconcile": PAYMENT_LOOKUP,
    "cbs.lookup": PAYMENT_LOOKUP,
    "npci.lookup": PAYMENT_LOOKUP,
    "ledger.lookup": PAYMENT_LOOKUP,
    "trust.lookup": PAYMENT_LOOKUP,
    "payment.assess": PAYMENT_LOOKUP,
    "travel.compare": Tool("travel", "travel.read", TravelSearch),
    "travel.book": Tool("travel", "travel.book", Quote),
    "travel.verify": Tool("travel", "travel.read", ReceiptLookup),
    "merchant.reconcile": Tool("merchant", "settlement.read", SettlementSearch),
    "support.file": Tool("support", "case.write", CaseInput),
    "support.verify": Tool("support", "case.write", ReceiptLookup),
}


class Denied(Exception):
    pass


class CapacityExceeded(Exception):
    pass


class QuoteChanged(Exception):
    pass


class InvalidResult(Exception):
    pass


Args = TypeVar("Args", bound=BaseModel)


class ToolGate:
    def __init__(self, db: Session, task: Task, clock):
        self.db = db
        self.task = task
        self.clock = clock
        self.calls = task.calls
        self.events: list[tuple[str, str, dict]] = []

    def add_event(self, kind: str, summary: str, **data):
        self.events.append((kind, summary, data))

    def check(self, tool: Tool, now: float):
        owner = self.task.owner
        active = self.db.get(AccessSession, self.task.session_id)
        if active is None or active.owner != owner or active.expires <= now or active.revoked:
            raise Denied("The task session expired or signed out. Sign in and resume.")
        if self.db.get(Identity, owner).paused:
            raise Denied("Agent access is paused in Privacy & Security.")
        agents = ROLES[ACCOUNTS[owner][1]]
        if tool.agent not in agents or self.task.agent not in agents:
            raise Denied("This specialist is unavailable for your account role.")
        if self.task.state != "queued":
            raise Denied("This task is not active.")
        scope = self.db.get(Grant, (owner, tool.agent, tool.scope))
        if scope is None or scope.expires <= now:
            raise Denied(f"Permission {tool.scope} is missing, expired, or revoked.")

    def check_decision(self, name: str):
        tool = TOOLS[name]
        try:
            self.check(tool, self.clock())
        except Denied as error:
            self.add_event("policy", str(error), tool=name, scope=tool.scope, decision="deny")
            raise

    def invoke(self, name: str, args: Args, execute: Callable[[Args], dict]) -> dict:
        tool = TOOLS[name]
        args = tool.schema.model_validate(args.model_dump())
        now = self.clock()
        approval = None
        try:
            self.check(tool, now)
            if self.calls >= MAX_CALLS:
                raise CapacityExceeded("The task reached its tool-call limit.")
            if isinstance(args, Quote):
                approval = self.db.get(Approval, self.task.id)
                if (
                    approval is None or approval.used or not approval.accepted or approval.expires <= now
                    or approval.session_id != self.task.session_id
                    or not compare_digest(approval.digest, action_digest(self.task.id, self.task.owner, args))
                ):
                    raise QuoteChanged("The booking needs a fresh approval.")
        except (Denied, CapacityExceeded, QuoteChanged) as error:
            self.add_event("policy", str(error), tool=name, scope=tool.scope, decision="deny")
            raise

        self.calls += 1
        self.add_event("policy", f"Permitted {name}.", tool=name, scope=tool.scope, decision="allow")
        self.add_event("tool_call", f"Started {name}.", tool=name, input=summarize_input(args))
        started = monotonic()
        try:
            result = execute(args)
            if monotonic() - started > 4:
                raise TimeoutError
        except Exception:
            self.add_event("tool_result", f"{name} did not complete.", tool=name, status="failed",
                           latency_ms=round((monotonic() - started) * 1000))
            raise
        if approval is not None:
            approval.used = True
        self.add_event("tool_result", f"{name} returned data.", tool=name, status="ok",
                       latency_ms=round((monotonic() - started) * 1000), result=summarize_result(result))
        return result


def summarize_input(args: BaseModel) -> dict:
    if isinstance(args, PaymentSearch):
        return {"amount_paise": args.amount_paise, "reference_provided": bool(args.reference_hash or args.record_id)}
    if isinstance(args, RecordLookup):
        return {"record": "owned demo transaction"}
    if isinstance(args, CaseInput):
        return {"case_type": args.kind}
    return args.model_dump(mode="json")


def summarize_result(result: dict) -> dict:
    allowed = {
        "found", "matches", "count", "status", "verified", "reference", "cbs_status", "npcI_status",
        "settlement_status", "risk_band", "risk_level", "rule", "beneficiary_credited",
        "discrepancy_paise", "available", "fare_paise",
    }
    return {key: value for key, value in result.items() if key in allowed}


class SandboxTools:
    def __init__(self, gate: ToolGate):
        self.gate = gate
        self.db = gate.db
        self.owner = gate.task.owner
        self.user_id = ACCOUNTS[self.owner][0]

    def search_payment(self, args: PaymentSearch) -> dict:
        query = self.db.query(Transaction).filter_by(user_id=self.user_id)
        if args.amount_paise is not None:
            query = query.filter_by(amount=args.amount_paise / 100)
        if args.record_id is not None:
            query = query.filter_by(id=args.record_id)
        records = [
            row for row in query.order_by(Transaction.id).all()
            if not args.reference_hash or compare_digest(args.reference_hash, fingerprint(row.utr))
        ]
        return {
            "matches": len(records),
            "transaction": self.payment_detail(records[0]) if len(records) == 1 else None,
        }

    @staticmethod
    def payment_detail(row: Transaction) -> dict:
        return {
            "id": row.id, "reference": f"•••• {row.utr[-4:]}", "amount_paise": round(row.amount * 100),
            "merchant": row.merchant_name, "status": row.status, "simulated": True,
        }

    def reconcile_payment(self, args: RecordLookup) -> dict:
        txn = self.db.query(Transaction).filter_by(id=args.record_id, user_id=self.user_id).one_or_none()
        if txn is None:
            raise Denied("The transaction is unavailable to this account.")
        facts = ReconciliationService(db=self.db).reconcile(
            txn.utr, self.user_id, txn.amount, channel="SANDBOX",
            query_provider=lambda name, query: self.gate.invoke(name, args, lambda _: query()),
        )
        facts["reversal_status"] = facts["raw"]["cbs"].get("reversal_status", "UNKNOWN")
        keys = {
            "cbs_found", "cbs_debited", "amount_matches", "amount_mismatch", "cbs_amount",
            "npcI_found", "npcI_status", "beneficiary_credited", "merchant_credit_status",
            "paytm_settlement_status", "ghost_success", "duplicate_debit", "invalid_utr",
            "user_mismatch", "reversal_status", "risk_signals", "policy_inputs",
        }
        # The policy engine needs flags, not raw provider payloads or legacy SLA copy.
        result = {key: facts[key] for key in keys}
        result["policy_inputs"] = {key: value for key, value in result["policy_inputs"].items() if key != "reasons"}
        return result

    @staticmethod
    def assess_payment(args: RecordLookup, facts: dict) -> dict:
        risk = RiskEngine().evaluate(facts)
        policy = PolicyEngine().decide(facts, risk, {"amount": facts["cbs_amount"]})
        allowed = not (policy["fraud_block"] or policy["info_request"])
        return {
            "risk_level": risk["risk_level"], "rule": "sandbox_case_allowed" if allowed else "sandbox_case_held",
            "safe_to_file": allowed, "fraud_block": bool(policy["fraud_block"]),
        }

    def compare_travel(self, args: TravelSearch) -> dict:
        rows = self.db.query(Bus).filter(
            Bus.date == args.date.isoformat(), Bus.seats > 0, Bus.fare_paise < args.budget_paise,
        ).order_by(Bus.fare_paise, Bus.departure, Bus.id).all()
        return {
            "count": len(rows),
            "options": [
                {
                    "quote": self.quote(row).model_dump(mode="json"),
                    "departure": row.departure, "arrival": row.arrival, "simulated": True,
                } for row in rows
            ],
        }

    @staticmethod
    def quote(row: Bus) -> Quote:
        return Quote(trip_id=row.id, date=row.date, fare_paise=row.fare_paise,
                     operator=row.operator, boarding=row.boarding)

    def book_travel(self, quote: Quote) -> dict:
        key = f"{quote.trip_id}:{quote.passenger}"
        existing = self.db.query(SandboxAction).filter_by(owner=self.owner, kind="booking", action_key=key).one_or_none()
        if existing is not None:
            if existing.evidence != quote.model_dump(mode="json"):
                raise InvalidResult("A sandbox booking already exists for this trip under different approved terms.")
            return self.receipt(existing)

        row = self.db.get(Bus, quote.trip_id)
        if row is None or row.seats < 1 or self.quote(row) != quote:
            raise QuoteChanged("The fare or availability changed. Review a new quote.")
        row.seats -= 1
        booking = SandboxAction(
            reference=f"DEMO-BUS-{uuid4().hex[:16].upper()}", owner=self.owner,
            kind="booking", action_key=key, status="BOOKED", evidence=quote.model_dump(mode="json"),
        )
        self.db.add(booking)
        self.db.flush()
        return self.receipt(booking)

    def reconcile_settlements(self, args: SettlementSearch) -> dict:
        rows = self.db.query(SettlementLine).filter_by(
            owner=self.owner, date=args.date.isoformat(),
        ).order_by(SettlementLine.id).all()
        payments = sum(row.amount_paise for row in rows if row.kind == "payment")
        batches = sum(row.amount_paise for row in rows if row.kind == "batch")
        return {
            "date": args.date.isoformat(), "count": len(rows), "payments_paise": payments,
            "batches_paise": batches, "discrepancy_paise": payments - batches,
            "records": [{"id": row.id, "kind": row.kind, "amount_paise": row.amount_paise} for row in rows],
            "simulated": True,
        }

    def file(self, args: CaseInput) -> dict:
        return self.receipt(ActionDispatcher(self.db).record_sandbox_case(
            self.owner, args.kind, args.action_key, args.evidence,
        ))

    def verify(self, args: ReceiptLookup, *, booking: bool = False) -> dict:
        row = self.db.query(SandboxAction).filter_by(owner=self.owner, reference=args.reference).one_or_none()
        if row is None or (row.kind == "booking") != booking:
            raise InvalidResult("The sandbox receipt could not be verified.")
        return {**self.receipt(row), "verified": True}

    @staticmethod
    def receipt(row: SandboxAction) -> dict:
        return {"reference": row.reference, "status": row.status, "evidence": row.evidence, "simulated": True}
