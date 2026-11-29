"""Scoped synthetic loan discovery, document prefilling, and approved submission."""

from dataclasses import asdict, dataclass
from decimal import Decimal, ROUND_HALF_UP
from hmac import compare_digest
import json
from secrets import token_urlsafe
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import Field, StrictBool
from python_multipart.exceptions import MultipartParseError
from sqlalchemy import ForeignKey, JSON, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.sandbox.contracts import Contract
from app.sandbox.loan_document import FIXTURES, extract_document
from app.sandbox.store import (
    ACCOUNTS, ROLES, AccessSession, Approval, Base, Grant, Identity, SandboxAction, SandboxStore, Task,
    fingerprint, iso, record,
)
from app.sandbox.tools import MAX_CALLS

APPROVAL_TTL = 300
MAX_DOCUMENT_BODY = 128_000
EDITABLE = {"needs_input", "awaiting_approval"}
REQUIRED_DOCUMENTS = ("AwaazLedger synthetic income statement",)
PAYMENT_TO_INCOME_PERCENT = 45


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    loan_type: str
    annual_rate_bps: int
    origination_fee_bps: int
    min_amount_paise: int
    max_amount_paise: int
    tenure_options: tuple[int, ...]
    minimum_monthly_income_paise: int

    def snapshot(self) -> dict:
        return {
            **asdict(self),
            "eligibility": ["Use an AwaazLedger synthetic applicant profile.",
                            "Meet the listed minimum synthetic monthly income.",
                            f"Estimated EMI is at most {PAYMENT_TO_INCOME_PERCENT}% of synthetic monthly income."],
            "required_documents": REQUIRED_DOCUMENTS,
        }


PERSONAL = Product("personal-flex", "Demo Personal Flex Loan", "personal", 1190, 100,
                   2_500_000, 30_000_000, (12, 24, 36), 1_500_000)
BUSINESS = Product("business-growth", "Demo Business Growth Loan", "business", 1390, 150,
                   5_000_000, 50_000_000, (12, 24, 36, 48), 2_500_000)
PRODUCTS = {product.id: product for product in (PERSONAL, BUSINESS)}


class DraftInput(Contract):
    product_id: str = Field(max_length=32)
    amount_paise: int = Field(strict=True, gt=0, le=50_000_000)
    tenure_months: int = Field(strict=True, gt=0, le=48)


class ReviewInput(Contract):
    review_id: str = Field(pattern=r"^[a-f0-9]{64}$")


class LoanApprovalInput(ReviewInput):
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{32,128}$")
    consent: StrictBool


class LoanDraft(Base):
    __tablename__ = "sandbox_loan_drafts"

    task_id: Mapped[str] = mapped_column(ForeignKey("sandbox_tasks.id", ondelete="CASCADE"), primary_key=True)
    product_id: Mapped[str] = mapped_column(String)
    amount_paise: Mapped[int] = mapped_column(Integer)
    tenure_months: Mapped[int] = mapped_column(Integer)
    document: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    revision: Mapped[str] = mapped_column(String, default="")


def draft_snapshot(draft: LoanDraft) -> dict:
    return {"product_id": draft.product_id, "amount_paise": draft.amount_paise, "tenure_months": draft.tenure_months}


def ready_draft(db, task) -> LoanDraft:
    existing = db.get(LoanDraft, task.id)
    if existing is not None:
        return existing
    business = task.request.get("loan_type") == "business"
    return LoanDraft(
        task_id=task.id, product_id=(BUSINESS if business else PERSONAL).id,
        amount_paise=task.request.get("amount_paise") or (20_000_000 if business else 5_000_000),
        tenure_months=task.request.get("tenure_months") or 24, document=None, revision="",
    )


def terms_error(draft: DraftInput | LoanDraft) -> str | None:
    product = PRODUCTS.get(draft.product_id)
    if product is None:
        return "Select a product from the synthetic catalog."
    if not product.min_amount_paise <= draft.amount_paise <= product.max_amount_paise:
        return "Enter an amount within the selected product range."
    if draft.tenure_months not in product.tenure_options:
        return "Choose a listed repayment term."
    return None


def rounded_paise(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def review_application(task: Task, draft: LoanDraft) -> tuple[dict | None, list[str]]:
    missing = [error] if (error := terms_error(draft)) else []
    document = draft.document
    if document is None:
        missing.append("Upload one of the provided synthetic income documents.")
    if missing:
        return None, missing
    product = PRODUCTS[draft.product_id]
    income = document["monthly_income_paise"]
    if income < product.minimum_monthly_income_paise:
        return None, ["The synthetic monthly income does not meet this product’s minimum."]

    monthly_rate = Decimal(product.annual_rate_bps) / 120_000
    factor = (1 + monthly_rate) ** draft.tenure_months
    installment = rounded_paise(draft.amount_paise * monthly_rate * factor / (factor - 1))
    if installment * 100 > income * PAYMENT_TO_INCOME_PERCENT:
        return None, ["Choose a smaller amount or a longer term to meet the synthetic EMI limit."]
    fee = rounded_paise(Decimal(draft.amount_paise) * product.origination_fee_bps / 10_000)
    review = {
        **draft_snapshot(draft), "product_name": product.name, "annual_rate_bps": product.annual_rate_bps,
        "emi_paise": installment, "fee_paise": fee, "total_repayment_paise": installment * draft.tenure_months + fee,
        "applicant": document["applicant"], "monthly_income_paise": income, "fixture_id": document["fixture_id"],
    }
    scope = ["loan.submit", task.id, task.owner, draft.revision, review]
    return {"id": fingerprint(json.dumps(scope, sort_keys=True)), **review}, []


def application_receipt(db, task, reference: str | None) -> dict | None:
    if reference is None:
        return None
    row = db.query(SandboxAction).filter_by(
        owner=task.owner, reference=reference, kind="loan_application", status="SUBMITTED",
    ).populate_existing().one_or_none()
    if row is None:
        return None
    return {"reference": row.reference, "status": row.status, "verified": True, "simulated": True}


def loan_snapshot(db, task, draft) -> dict:
    review, missing = review_application(task, draft)
    receipt = application_receipt(db, task, task.result.get("loan_application", {}).get("reference"))
    return {
        "simulated": True, "products": [product.snapshot() for product in PRODUCTS.values()],
        "fixtures": [fixture.metadata() for fixture in FIXTURES.values()], "draft": draft_snapshot(draft),
        "document": draft.document, "review": review, "missing": missing, "application": receipt,
    }


def problem(status: int, message: str) -> JSONResponse:
    return JSONResponse({"detail": message}, status_code=status)


def register_loan_routes(api: APIRouter, store: SandboxStore, signed_in, authenticated):
    prefix = "/tasks/{task_id}/loan"

    def event(db, task, kind, summary, **data):
        record(db, task.owner, store.clock(), kind, summary, task=task, data={"agent": "loan", **data})

    def owned(db, session, task_id):
        authenticated(db, session)
        task = db.get(Task, task_id)
        if task is None or task.owner != session.owner or task.agent != "loan":
            raise HTTPException(404, "Sandbox loan task was not found.")
        return task

    def gate(db, task, tool, *, submit=False, states=None, track=True, cost=0):
        now = store.clock()
        scopes = ("loan.plan", "loan.submit") if submit else ("loan.plan",)
        if "loan" not in ROLES[ACCOUNTS[task.owner][1]]:
            denied = (403, "This account cannot use the Loan Agent.", "role_denied")
        elif db.get(Identity, task.owner).paused:
            denied = (403, "Resume agent access in Privacy & Security first.", "account_paused")
        elif states is not None and task.state not in states:
            denied = (409, "This loan task cannot take that action in its current state.", "task_state")
        elif cost and task.calls + cost > MAX_CALLS - (0 if submit else 2):
            denied = (409, "The loan task reached its tool-call limit.", "capacity")
        else:
            denied = None
        for scope in scopes:
            grant = db.get(Grant, (task.owner, "loan", scope))
            if denied is None and (grant is None or grant.expires <= now):
                denied = (403, f"Grant {scope} in Privacy & Security first.", "grant_required")
            if denied:
                status, message, reason = denied
                event(db, task, "policy", "Loan action blocked by sandbox policy.", tool=tool, scope=scope,
                      decision="deny", reason=reason)
                return problem(status, message)
            if track:
                event(db, task, "policy", "Loan action permitted by sandbox policy.", tool=tool, scope=scope,
                      decision="allow")
        return None

    def apply_changes(db, task, draft):
        now = store.clock()
        draft.revision = uuid4().hex
        db.add(draft)
        review, missing = review_application(task, draft)
        approval = db.get(Approval, task.id)
        if review:
            if approval is None:
                approval = Approval(task_id=task.id, digest=review["id"], expires=now + APPROVAL_TTL)
                db.add(approval)
            else:
                approval.digest, approval.expires = review["id"], now + APPROVAL_TTL
                approval.token_hash = approval.session_id = None
            task.state, task.step = "awaiting_approval", 2
            task.message = "Review the exact loan terms and synthetic form before approving sandbox submission."
            event(db, task, "approval", "Sandbox loan application is ready for manual review.",
                  status="waiting", action="loan.submit")
        else:
            if approval is not None:
                db.delete(approval)
            task.state, task.step, task.message = "needs_input", 1, " ".join(missing)
        task.updated = now
        event(db, task, "task_state", task.message, state=task.state)

    @api.get(prefix)
    def view(task_id: str, session: AccessSession = Depends(signed_in)):
        with store.write() as db:
            task = owned(db, session, task_id)
            denied = gate(db, task, "loan.catalog", track=False)
            return denied if denied is not None else loan_snapshot(db, task, ready_draft(db, task))

    @api.get(prefix + "/fixtures/{fixture_id}")
    def fixture_file(task_id: str, fixture_id: str, session: AccessSession = Depends(signed_in)):
        with store.write() as db:
            task = owned(db, session, task_id)
            denied = gate(db, task, "loan.fixture", track=False)
            if denied is not None:
                return denied
        fixture = FIXTURES.get(fixture_id)
        if fixture is None:
            raise HTTPException(404, "Synthetic document was not found.")
        return FileResponse(fixture.path, filename=fixture.filename, media_type="image/png")

    def document_started(session, task_id):
        if not store.rate_limit(f"loan-document:{session.owner}", 8):
            return problem(429, "Too many document requests. Try again in a minute.")
        with store.write() as db:
            task = owned(db, session, task_id)
            denied = gate(db, task, "loan.document", states=EDITABLE, cost=1)
            if denied is not None:
                return denied
            event(db, task, "tool_call", "Started synthetic document validation and local extraction.",
                  tool="loan.document")
            task.calls += 1
            return ready_draft(db, task).revision

    def document_saved(session, task_id, revision, document, *, oversized=False):
        with store.write() as db:
            task = owned(db, session, task_id)
            denied = gate(db, task, "loan.document", states=EDITABLE, track=False)
            if denied is not None:
                return denied
            if document is None:
                event(db, task, "document_refused", "Upload refused. Only bundled synthetic documents are accepted.",
                      tool="loan.document", status="denied", reason="upload_limit" if oversized else "unrecognized_fixture")
                if oversized:
                    return problem(413, "Use a bundled synthetic PNG under 128 KB.")
                return problem(422, "Upload one of the unchanged synthetic PNGs provided by the app.")
            draft = ready_draft(db, task)
            if draft.revision != revision:
                return problem(409, "The application draft changed. Reload it before uploading again.")
            event(db, task, "tool_result", "Validated document fields and prefilled the synthetic application.",
                  tool="loan.document", status="ok", source=document["source"])
            if draft.document != document:
                draft.document = document
                apply_changes(db, task, draft)
            return loan_snapshot(db, task, draft)

    @api.post(prefix + "/document")
    async def document_upload(task_id: str, request: Request, session: AccessSession = Depends(signed_in)):
        revision = await run_in_threadpool(document_started, session, task_id)
        if isinstance(revision, JSONResponse):
            return revision
        # Bound the full multipart payload below the parser's disk-spooling threshold.
        if len(await request.body()) > MAX_DOCUMENT_BODY:
            return await run_in_threadpool(document_saved, session, task_id, revision, None, oversized=True)
        content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        if content_type != "multipart/form-data":
            return await run_in_threadpool(document_saved, session, task_id, revision, None)
        try:
            async with request.form(max_files=1, max_fields=0) as form:
                file = form.get("file")
                content = await file.read() if isinstance(file, UploadFile) else b""
        except (StarletteHTTPException, MultipartParseError):
            content = b""
        document = await run_in_threadpool(extract_document, content)
        return await run_in_threadpool(document_saved, session, task_id, revision, document)

    @api.put(prefix + "/draft")
    def update_draft(task_id: str, payload: DraftInput, session: AccessSession = Depends(signed_in)):
        if not store.rate_limit(f"loan-edit:{session.owner}", 40):
            return problem(429, "Too many loan updates. Try again in a minute.")
        with store.write() as db:
            task = owned(db, session, task_id)
            denied = gate(db, task, "loan.draft", states=EDITABLE, cost=1)
            if denied is not None:
                return denied
            if error := terms_error(payload):
                event(db, task, "tool_result", "Loan draft rejected because terms are outside the catalog.",
                      tool="loan.draft", status="denied", reason="invalid_terms")
                return problem(422, error)
            draft = ready_draft(db, task)
            if draft_snapshot(draft) != payload.model_dump():
                event(db, task, "tool_call", "Started updating the synthetic loan draft.", tool="loan.draft")
                task.calls += 1
                draft.product_id, draft.amount_paise, draft.tenure_months = (
                    payload.product_id, payload.amount_paise, payload.tenure_months,
                )
                apply_changes(db, task, draft)
                event(db, task, "tool_result", "Saved the synthetic terms and evaluated eligibility.",
                      tool="loan.draft", status="ok")
            return loan_snapshot(db, task, draft)

    def approval_denied(db, task, message, *, status=409, reason="approval_mismatch"):
        event(db, task, "approval", message, action="loan.submit", status="denied", reason=reason)
        return problem(status, message)

    @api.post(prefix + "/approval-token")
    def approval_token(task_id: str, payload: ReviewInput, session: AccessSession = Depends(signed_in)):
        if not store.rate_limit(f"loan-approve:{session.owner}", 20):
            return problem(429, "Too many approval requests. Try again in a minute.")
        with store.write() as db:
            task = owned(db, session, task_id)
            denied = gate(db, task, "loan.approval_token", submit=True, states={"awaiting_approval"})
            if denied is not None:
                return denied
            approval = db.get(Approval, task.id)
            review, _ = review_application(task, ready_draft(db, task))
            if (approval is None or approval.used or review is None or
                    not compare_digest(approval.digest, review["id"]) or not compare_digest(review["id"], payload.review_id)):
                return approval_denied(db, task, "Review the current synthetic loan application before approving.")
            token = token_urlsafe(32)
            approval.token_hash, approval.session_id = fingerprint(token), session.id
            approval.expires = store.clock() + APPROVAL_TTL
            event(db, task, "approval", "Issued an approval challenge for the exact loan draft.",
                  action="loan.submit", status="waiting")
            return {"token": token, "expires": iso(approval.expires)}

    @api.post(prefix + "/approve")
    def approve(task_id: str, payload: LoanApprovalInput, session: AccessSession = Depends(signed_in)):
        if not store.rate_limit(f"loan-approve:{session.owner}", 20):
            return problem(429, "Too many approval requests. Try again in a minute.")
        with store.write() as db:
            task = owned(db, session, task_id)
            denied = gate(db, task, "loan.submit", submit=True, states={"awaiting_approval", "verified"},
                          cost=0 if task.state == "verified" else 2)
            if denied is not None:
                return denied
            if not payload.consent:
                return approval_denied(db, task, "Explicit consent is required for sandbox submission.",
                                       status=422, reason="consent_required")
            draft = ready_draft(db, task)
            approval = db.get(Approval, task.id)
            if (approval is None or not compare_digest(approval.digest, payload.review_id) or
                    approval.session_id != session.id or not compare_digest(approval.token_hash or "", fingerprint(payload.token))):
                return approval_denied(db, task, "The loan approval token is invalid. Review the current application.")
            if approval.expires <= store.clock():
                return approval_denied(db, task, "The loan approval expired. Review the current application again.",
                                       reason="approval_expired")
            if approval.used and task.state == "verified":
                return loan_snapshot(db, task, draft)
            review, _ = review_application(task, draft)
            if approval.used or task.state != "awaiting_approval" or review is None or not compare_digest(approval.digest, review["id"]):
                return approval_denied(db, task, "The current loan application needs a new review.")

            event(db, task, "approval", "Explicit sandbox loan approval recorded.", action="loan.submit", status="approved")
            event(db, task, "tool_call", "Started sandbox loan submission.", tool="loan.submit")
            terms = {key: review[key] for key in (
                "product_id", "amount_paise", "tenure_months", "annual_rate_bps", "emi_paise", "fee_paise", "fixture_id",
            )}
            key = fingerprint(json.dumps(terms, sort_keys=True))
            row = db.query(SandboxAction).filter_by(owner=task.owner, kind="loan_application", action_key=key).one_or_none()
            deduplicated = row is not None
            if row is None:
                row = SandboxAction(reference=f"DEMO-LOAN-{uuid4().hex[:16].upper()}", owner=task.owner,
                                    kind="loan_application", action_key=key, status="SUBMITTED", evidence=terms)
                db.add(row)
                db.flush()
            event(db, task, "tool_result", "Sandbox application record is available.", tool="loan.submit",
                  status="deduplicated" if deduplicated else "ok")
            event(db, task, "tool_call", "Started verification of the stored sandbox application.", tool="loan.verify")
            receipt = application_receipt(db, task, row.reference)
            if receipt is None or row.evidence != terms:
                raise HTTPException(503, "The sandbox application could not be verified. Try again.")
            approval.accepted = approval.used = True
            task.state, task.step, task.updated, task.session_id = "verified", len(task.plan), store.clock(), session.id
            task.calls += 2
            task.result = {"loan_application": receipt}
            task.message = "Sandbox application recorded and verified. Status is submitted for simulation."
            event(db, task, "verification", "Verified the sandbox application against the stored record.",
                  tool="loan.verify", status="verified")
            event(db, task, "task_state", task.message, state=task.state)
            return loan_snapshot(db, task, draft)
