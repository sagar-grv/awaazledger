"""Separately launched local sandbox API. Legacy routes are mounted by app.main."""

import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from hmac import compare_digest
import json
import logging
import os
from pathlib import Path
from secrets import token_urlsafe
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.core.config import settings
from app.models.transaction import Transaction
from app.sandbox.contracts import (
    ApprovalInput, CreateGoal, GoalInput, Login, Pause, Permission, Quote, TaskControl,
    VoiceSample, action_digest, normalized, parse_goal,
)
from app.sandbox.evidence import EvidenceRefused, MAX_IMAGE_BYTES, scan_screenshot
from app.sandbox.orchestrator import GoalOrchestrator, PLANS, TERMINAL
from app.sandbox.store import (
    ACCOUNTS, IST, ROLES, SCOPES, AccessSession, Activity, Approval, Evidence, Grant, Identity,
    SandboxStore, Task, fingerprint, iso, record,
)
from app.sandbox.tools import SandboxTools
from app.services.voice_ingestion_service import transcribe_voice

PREFIX = "/api/v1/sandbox"
SESSION_TTL = 3600
CONSENT_TTL = 1800
MAX_BODY = MAX_IMAGE_BYTES + 16_384
logger = logging.getLogger(__name__)


async def run_worker(orchestrator: GoalOrchestrator):
    while True:
        try:
            busy = await asyncio.to_thread(orchestrator.tick)
        except OperationalError:
            logger.warning("Sandbox task storage is temporarily unavailable.")
            busy = False
        await asyncio.sleep(0.06 if busy else 0.25)


class SandboxHTTP:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def safe_send(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
            await send(message)

        if scope["method"] not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, safe_send)
            return

        body = bytearray()
        while True:
            chunk = await receive()
            if chunk["type"] == "http.disconnect":
                return
            data = chunk.get("body", b"")
            if len(body) + len(data) > MAX_BODY:
                await JSONResponse({"detail": "Request is too large."}, status_code=413)(scope, receive, safe_send)
                return
            body.extend(data)
            if not chunk.get("more_body"):
                break

        delivered = False

        async def replay():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, safe_send)


def problem(code: int, message: str) -> JSONResponse:
    return JSONResponse({"detail": message}, status_code=code)


def visible_intent(task: Task) -> dict:
    fields = {key: task.request[key] for key in ("amount_paise", "route", "budget_paise", "date") if key in task.request}
    if task.request.get("reference_hash") or task.request.get("record_id"):
        fields["reference_provided"] = True
    return fields


def task_snapshot(task: Task) -> dict:
    current_quote = task.context.get("quote") if task.state == "awaiting_approval" else None
    return {
        "id": task.id, "agent": task.agent, "state": task.state, "plan": task.plan, "intent": visible_intent(task),
        "step": task.step, "message": task.message, "result": task.result, "updated": iso(task.updated),
        "quote": current_quote, "options": task.context.get("options", []) if current_quote else [],
        "approval_expires": iso(task.context["approval_expires"]) if current_quote else None,
        "simulated": True,
    }


def create_app(store: SandboxStore, *, automatic: bool = True, web_dir: Path | None = None,
               instance: str | None = None) -> FastAPI:
    orchestrator = GoalOrchestrator(store)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if not settings.DEMO_MODE:
            raise RuntimeError("The mobile sandbox requires DEMO_MODE=true.")
        store.initialize()
        worker = asyncio.create_task(run_worker(orchestrator)) if automatic else None
        try:
            yield
        finally:
            if worker is not None:
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker

    app = FastAPI(title="AwaazLedger Mobile Sandbox", lifespan=lifespan)
    app.add_middleware(SandboxHTTP)
    app.add_middleware(
        CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "https://localhost"],
        allow_methods=["GET", "POST", "PUT"], allow_headers=["Authorization", "Content-Type"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])
    api = APIRouter(prefix=PREFIX)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        return problem(422, "Check the required fields and try again.")

    @app.exception_handler(OperationalError)
    async def storage_unavailable(_request, _error):
        return problem(503, "Sandbox storage is temporarily unavailable.")

    def signed_in(authorization: Annotated[str | None, Header()] = None) -> AccessSession:
        prefix, _, token = (authorization or "").partition(" ")
        if prefix.lower() != "bearer" or not 32 <= len(token) <= 128:
            raise HTTPException(401, "Sign in to your sandbox account.")
        with store.read() as db:
            session = db.get(AccessSession, fingerprint(token))
            if session is None or session.revoked or session.expires <= store.clock():
                raise HTTPException(401, "This sandbox session expired. Sign in again.")
            return session

    def authenticated(db: Session, session: AccessSession):
        active = db.get(AccessSession, session.id)
        if active is None or active.revoked or active.expires <= store.clock():
            raise HTTPException(401, "This sandbox session expired. Sign in again.")

    def owned(db: Session, session: AccessSession, task_id: str) -> Task:
        task = db.get(Task, task_id)
        if task is None or task.owner != session.owner:
            raise HTTPException(404, "Sandbox task was not found.")
        return task

    def audit(db: Session, session: AccessSession, kind: str, summary: str, *, task=None, **data):
        record(db, session.owner, store.clock(), kind, summary, task=task, data=data)

    def direct_scope(db: Session, session: AccessSession, agent: str, scope: str, tool: str) -> bool:
        authenticated(db, session)
        grant = db.get(Grant, (session.owner, agent, scope))
        ok = (
            agent in ROLES[ACCOUNTS[session.owner][1]] and not db.get(Identity, session.owner).paused
            and grant is not None and grant.expires > store.clock()
        )
        audit(db, session, "policy", f"{tool} {'permitted' if ok else 'blocked'} by sandbox policy.",
              tool=tool, scope=scope, decision="allow" if ok else "deny")
        return ok

    def new_request(db: Session, session: AccessSession, value: GoalInput, *, agent=None, existing=None):
        owner = session.owner
        fields = dict(existing or {})
        if value.transaction_id:
            if agent not in {None, "payment"}:
                raise HTTPException(422, "This reference is available for payment tasks.")
            fields["record_id"] = value.transaction_id
            agent = "payment"
        if value.evidence_id:
            evidence = db.get(Evidence, value.evidence_id)
            if evidence is None or evidence.owner != owner or evidence.expires <= store.clock():
                raise HTTPException(404, "Screenshot evidence was not found or expired.")
            if agent not in {None, "payment"}:
                raise HTTPException(422, "Screenshot evidence is available for payment tasks.")
            fields.update(evidence.fields)
            agent = "payment"
        today = datetime.fromtimestamp(store.clock(), IST).date()
        selected, fields, question = parse_goal(value.text, today, agent, fields)
        return selected, fields, question

    @api.get("/health")
    def health():
        return JSONResponse(
            {"status": "ok", "mode": "sandbox", "simulated": True},
            headers={"X-Awaaz-Demo-Instance": instance} if instance else None,
        )

    @api.post("/session")
    def login(payload: Login, request: Request):
        peer = request.client.host if request.client else "local"
        if not store.rate_limit(f"login:{fingerprint(peer)}", 8):
            raise HTTPException(429, "Too many attempts. Try again in a minute.")
        expected = store.credentials.get(payload.account)
        matched = compare_digest(expected or fingerprint("unprovisioned"), fingerprint(payload.code))
        if expected is None or not matched:
            raise HTTPException(401, "Enter a provisioned sandbox account and access code.")
        token = token_urlsafe(32)
        expires = store.clock() + SESSION_TTL
        with store.write() as db:
            db.add(AccessSession(id=fingerprint(token), owner=payload.account, expires=expires))
        return {
            "token": token, "account": payload.account, "role": ACCOUNTS[payload.account][1],
            "expires": iso(expires), "simulated": True,
        }

    @api.post("/logout")
    def logout(session: AccessSession = Depends(signed_in)):
        with store.write() as db:
            db.get(AccessSession, session.id).revoked = True
            audit(db, session, "session", "Sandbox session signed out.")
        return {"status": "signed_out"}

    @api.get("/permissions")
    def permissions(session: AccessSession = Depends(signed_in)):
        with store.read() as db:
            authenticated(db, session)
            role = ACCOUNTS[session.owner][1]
            now = store.clock()
            grants = {(row.agent, row.scope): row.expires for row in db.query(Grant).filter_by(owner=session.owner)}
            return {
                "paused": db.get(Identity, session.owner).paused,
                "permissions": [
                    {"agent": agent, "scope": scope, "label": label,
                     "expires": iso(expires) if (expires := grants.get((agent, scope), 0)) > now else None}
                    for agent in ROLES[role] for scope, label in SCOPES[agent].items()
                ],
            }

    @api.put("/permissions")
    def update_permission(payload: Permission, session: AccessSession = Depends(signed_in)):
        if payload.agent not in ROLES[ACCOUNTS[session.owner][1]] or payload.scope not in SCOPES[payload.agent]:
            raise HTTPException(403, "This permission is unavailable for your account role.")
        with store.write() as db:
            authenticated(db, session)
            key = (session.owner, payload.agent, payload.scope)
            grant = db.get(Grant, key)
            if payload.granted:
                expiry = store.clock() + CONSENT_TTL
                if grant is None:
                    db.add(Grant(owner=session.owner, agent=payload.agent, scope=payload.scope, expires=expiry))
                else:
                    grant.expires = expiry
            elif grant is not None:
                db.delete(grant)
                if payload.scope == "travel.book":
                    for approval in db.query(Approval).join(Task, Approval.task_id == Task.id).filter(
                        Task.owner == session.owner, Approval.used.is_(False),
                    ):
                        approval.accepted = False
                        approval.token_hash = None
            audit(db, session, "permission", f"Permission {'granted' if payload.granted else 'revoked'}.",
                  scope=payload.scope, agent=payload.agent, granted=payload.granted)
        return {"granted": payload.granted}

    @api.put("/pause")
    def pause(payload: Pause, session: AccessSession = Depends(signed_in)):
        with store.write() as db:
            authenticated(db, session)
            db.get(Identity, session.owner).paused = payload.paused
            audit(db, session, "permission", f"Agent access {'paused' if payload.paused else 'resumed'}.")
        return {"paused": payload.paused}

    @api.post("/tasks", status_code=201)
    def create_task(payload: CreateGoal, session: AccessSession = Depends(signed_in)):
        if not store.rate_limit(f"task:{session.owner}", 12):
            raise HTTPException(429, "Task limit reached. Try again in a minute.")
        request_digest = fingerprint(json.dumps([normalized(payload.text), payload.language, payload.evidence_id, payload.transaction_id], ensure_ascii=False))
        with store.write() as db:
            authenticated(db, session)
            existing = db.query(Task).filter_by(owner=session.owner, request_key=payload.request_key).one_or_none()
            if existing is not None:
                if not compare_digest(request_digest, existing.request_digest):
                    raise HTTPException(409, "This request key belongs to a different goal.")
                return task_snapshot(existing)
            agent, fields, question = new_request(db, session, payload)
            now = store.clock()
            plan = PLANS.get(agent, [])
            task = Task(
                id=uuid4().hex, owner=session.owner, session_id=session.id,
                request_key=payload.request_key, request_digest=request_digest,
                agent=agent or "unclassified", request=fields, plan=plan, context={}, result={},
                state="needs_input" if question else "queued", step=0,
                message=question or plan[0], updated=now, run_after=now,
            )
            db.add(task)
            audit(db, session, "intent", "Received a demo goal.", task=task, language=payload.language, fields=visible_intent(task))
            if agent:
                audit(db, session, "agent", "Selected a specialist.", task=task, agent=agent)
                audit(db, session, "plan", "Created a bounded plan.", task=task, plan=plan)
            return task_snapshot(task)

    @api.get("/tasks")
    def list_tasks(session: AccessSession = Depends(signed_in)):
        with store.read() as db:
            authenticated(db, session)
            rows = db.query(Task).filter_by(owner=session.owner).order_by(Task.updated.desc(), Task.id).limit(100)
            return [task_snapshot(task) for task in rows]

    @api.get("/tasks/{task_id}")
    def get_task(task_id: str, session: AccessSession = Depends(signed_in)):
        with store.read() as db:
            authenticated(db, session)
            return task_snapshot(owned(db, session, task_id))

    @api.post("/tasks/{task_id}/clarification")
    def clarify(task_id: str, payload: GoalInput, session: AccessSession = Depends(signed_in)):
        if not store.rate_limit(f"edit:{session.owner}", 30):
            raise HTTPException(429, "Too many task updates. Try again in a minute.")
        with store.write() as db:
            authenticated(db, session)
            task = owned(db, session, task_id)
            if task.state != "needs_input":
                raise HTTPException(409, "This task is not waiting for more details.")
            previous = task.agent if task.agent in PLANS else None
            agent, fields, question = new_request(db, session, payload, agent=previous, existing=task.request)
            now = store.clock()
            task.agent, task.request = agent or "unclassified", fields
            task.state = "needs_input" if question else "queued"
            task.plan = PLANS.get(agent, [])
            task.message, task.session_id = question or task.plan[0], session.id
            task.updated = task.run_after = now
            audit(db, session, "intent", "Received clarification.", task=task, language=payload.language, fields=visible_intent(task))
            if previous != agent and agent:
                audit(db, session, "agent", "Selected a specialist.", task=task, agent=agent)
                audit(db, session, "plan", "Created a bounded plan.", task=task, plan=task.plan)
            return task_snapshot(task)

    @api.post("/tasks/{task_id}/control")
    def control_task(task_id: str, payload: TaskControl, session: AccessSession = Depends(signed_in)):
        if not store.rate_limit(f"edit:{session.owner}", 30):
            raise HTTPException(429, "Too many task updates. Try again in a minute.")
        with store.write() as db:
            authenticated(db, session)
            task = owned(db, session, task_id)
            action = payload.action
            if task.state in TERMINAL:
                raise HTTPException(409, "This task has already ended.")
            if action == "decline" and task.state != "awaiting_approval":
                raise HTTPException(409, "This task has no pending approval.")
            if action in {"cancel", "decline"}:
                task.state = "cancelled"
                task.message = "Sandbox booking approval declined." if action == "decline" else "Task cancelled."
                if task.context.get("booking_reference"):
                    task.message = "Task cancelled after a sandbox booking was recorded."
                elif task.context.get("case_reference"):
                    task.message = "Task cancelled after a sandbox case was recorded."
                approval = db.get(Approval, task.id)
                if approval and not approval.used:
                    db.delete(approval)
            elif action == "pause" and task.state != "paused":
                task.suspended_state, task.state = task.state, "paused"
                task.message = "Task paused."
            elif action == "resume" and task.state in {"paused", "blocked"}:
                if db.get(Identity, session.owner).paused:
                    raise HTTPException(409, "Resume agent access in Privacy & Security first.")
                task.state = task.suspended_state or "queued"
                task.suspended_state = None
                task.session_id = session.id
                task.run_after = store.clock()
                task.message = {
                    "awaiting_approval": "Review the fare before approving.",
                    "needs_input": "Enter the missing details to continue.",
                }.get(task.state, "Task queued to resume.")
            else:
                raise HTTPException(409, "This task cannot take that action in its current state.")
            task.updated = store.clock()
            audit(db, session, "approval" if action == "decline" else "task_state", task.message, task=task, action=action)
            return task_snapshot(task)

    def approval_for(db: Session, task: Task, quote: Quote, session: AccessSession):
        approval = db.get(Approval, task.id)
        if approval is None or task.state != "awaiting_approval" or approval.used or approval.accepted:
            return None, "There is no pending approval for this task."
        if approval.expires <= store.clock():
            task.state, task.step, task.context = "queued", 0, {}
            task.run_after = task.updated = store.clock()
            task.message = "Approval expired. Checking available fares again."
            db.delete(approval)
            audit(db, session, "replan", task.message, task=task, plan=task.plan)
            return None, task.message
        if not compare_digest(approval.digest, action_digest(task.id, task.owner, quote)):
            return None, "The approval details differ from the current quote."
        if db.get(Identity, task.owner).paused:
            return None, "Agent access is paused in Privacy & Security."
        grant = db.get(Grant, (task.owner, "travel", "travel.book"))
        if grant is None or grant.expires <= store.clock():
            return None, "Grant sandbox booking permission in Privacy & Security."
        return approval, None

    @api.post("/tasks/{task_id}/approval-token")
    def approval_token(task_id: str, quote: Quote, session: AccessSession = Depends(signed_in)):
        if not store.rate_limit(f"edit:{session.owner}", 30):
            raise HTTPException(429, "Too many task updates. Try again in a minute.")
        with store.write() as db:
            authenticated(db, session)
            task = owned(db, session, task_id)
            approval, reason = approval_for(db, task, quote, session)
            if approval is None:
                audit(db, session, "approval", reason, task=task, status="denied")
                return problem(409, reason)
            token = token_urlsafe(32)
            approval.token_hash = fingerprint(token)
            approval.session_id = session.id
            return {"token": token, "expires": iso(approval.expires)}

    @api.post("/tasks/{task_id}/approve")
    def approve(task_id: str, payload: ApprovalInput, session: AccessSession = Depends(signed_in)):
        if not store.rate_limit(f"edit:{session.owner}", 30):
            raise HTTPException(429, "Too many task updates. Try again in a minute.")
        with store.write() as db:
            authenticated(db, session)
            task = owned(db, session, task_id)
            approval, reason = approval_for(db, task, payload.quote, session)
            if approval is None or approval.session_id != session.id or not compare_digest(
                approval.token_hash or "", fingerprint(payload.token),
            ):
                message = reason or "The approval token is invalid or already consumed."
                audit(db, session, "approval", message, task=task, status="denied")
                return problem(409, message)
            approval.token_hash = None
            approval.accepted = True
            task.state, task.session_id = "queued", session.id
            task.message = "Approval recorded. Rechecking the sandbox fare."
            task.updated = task.run_after = store.clock()
            audit(db, session, "approval", task.message, task=task, status="approved", fare_paise=payload.quote.fare_paise)
            return task_snapshot(task)

    @api.get("/activity")
    def activity(after: Annotated[int, Query(ge=0)] = 0, task_id: str | None = None,
                 session: AccessSession = Depends(signed_in)):
        with store.read() as db:
            authenticated(db, session)
            query = db.query(Activity).filter(Activity.owner == session.owner, Activity.id > after)
            if task_id:
                owned(db, session, task_id)
                query = query.filter_by(task_id=task_id)
            rows = query.order_by(Activity.id).limit(100).all()
            return {
                "events": [{"id": row.id, "task_id": row.task_id, "kind": row.kind, "summary": row.summary,
                            "data": row.data, "timestamp": iso(row.timestamp), "simulated": True} for row in rows],
                "next_cursor": rows[-1].id if rows else after,
            }

    @api.get("/transactions")
    def transactions(session: AccessSession = Depends(signed_in)):
        with store.write() as db:
            if not direct_scope(db, session, "payment", "transaction.read", "payment.list"):
                return problem(403, "Demo transactions require active transaction-read permission.")
            audit(db, session, "tool_call", "Started payment.list.", tool="payment.list")
            rows = db.query(Transaction).filter_by(user_id=ACCOUNTS[session.owner][0]).order_by(Transaction.id).limit(50)
            result = [SandboxTools.payment_detail(row) for row in rows]
            audit(db, session, "tool_result", "Loaded owned demo transactions.", tool="payment.list", count=len(result))
            return result

    @api.post("/evidence")
    def screenshot(file: Annotated[UploadFile, File()], session: AccessSession = Depends(signed_in)):
        if not store.rate_limit(f"media:{session.owner}", 6):
            raise HTTPException(429, "Too many media requests. Try again in a minute.")
        with store.write() as db:
            if not direct_scope(db, session, "payment", "transaction.read", "evidence.ocr"):
                return problem(403, "Screenshot evidence requires active transaction-read permission.")
            audit(db, session, "tool_call", "Started local screenshot extraction.", tool="evidence.ocr")
        try:
            fields = scan_screenshot(file.file.read(MAX_IMAGE_BYTES + 1))
        except EvidenceRefused as error:
            with store.write() as db:
                audit(db, session, "evidence_refused", str(error), tool="evidence.ocr")
            return problem(422, str(error))
        with store.write() as db:
            if not direct_scope(db, session, "payment", "transaction.read", "evidence.ocr"):
                return problem(403, "Screenshot evidence requires active transaction-read permission.")
            evidence = Evidence(id=uuid4().hex, owner=session.owner, fields=fields, expires=store.clock() + 900)
            db.add(evidence)
            audit(db, session, "tool_result", "Extracted allowlisted demo payment fields.", tool="evidence.ocr")
            return {"id": evidence.id, "has_amount": "amount_paise" in fields,
                    "has_reference": "reference_hash" in fields, "simulated": True}

    @api.post("/voice")
    def voice(payload: VoiceSample, session: AccessSession = Depends(signed_in)):
        if not store.rate_limit(f"media:{session.owner}", 6):
            raise HTTPException(429, "Too many media requests. Try again in a minute.")
        with store.write() as db:
            if not direct_scope(db, session, "payment", "transaction.read", "evidence.voice"):
                return problem(403, "Demo payment voice samples require transaction-read permission.")
            audit(db, session, "tool_call", "Started bundled voice transcription.", tool="evidence.voice")
            result = transcribe_voice(payload.fixture, b"", mock_only=True)
            audit(db, session, "tool_result", "Transcribed a bundled demo voice sample.", tool="evidence.voice")
            return {"transcript": result["transcript"], "language": result["language"], "simulated": True}

    app.include_router(api)
    if web_dir is not None:
        if not (web_dir / "index.html").is_file():
            raise ValueError("The mobile sandbox web bundle has no index.html.")
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="sandbox-web")
    return app


_web_dir = os.getenv("AWAAZ_SANDBOX_WEB_DIR")
app = create_app(
    SandboxStore(
        Path(os.getenv("AWAAZ_SANDBOX_DB", "awaaz-mobile.sqlite3")),
        {alias: os.environ[f"AWAAZ_SANDBOX_{alias.upper()}_CODE"] for alias in ACCOUNTS
         if f"AWAAZ_SANDBOX_{alias.upper()}_CODE" in os.environ},
    ),
    web_dir=Path(_web_dir) if _web_dir else None,
    instance=os.getenv("AWAAZ_SANDBOX_INSTANCE"),
)
