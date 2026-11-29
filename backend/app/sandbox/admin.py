"""Read-only, redacted operations view for the mobile sandbox database."""

from collections import Counter, defaultdict
from pathlib import Path
import re
from threading import Lock
from time import monotonic

from fastapi import APIRouter
from fastapi.responses import FileResponse
from sqlalchemy import case, func, or_

from app.sandbox.coordination import children_for, coordinated_state
from app.sandbox.groq import execution
from app.sandbox.store import ACCOUNTS, ADMIN_ROLE, SCOPES, Activity, Approval, SandboxAction, Task, iso
from app.sandbox.tools import TOOLS

admin_assets = APIRouter(include_in_schema=False)
ASSETS = Path(__file__).with_name("admin_web")
PAGE_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
    "Referrer-Policy": "no-referrer",
}
EVENT_LIMIT = 200
TABLE_LIMIT = 100
CASE_KINDS = ("payment_case", "settlement_case", "support_case", "handoff")
RECORD_KINDS = (*CASE_KINDS, "booking", "loan_application")
TASK_STATES = frozenset({"queued", "verified", "handoff", "pending", "awaiting_approval", "needs_input",
                         "paused", "failed", "blocked", "cancelled"})
PENDING_STATES = {"handoff", "pending", "awaiting_approval", "needs_input", "paused"}
PROVIDER_ERRORS = {"authentication", "access_denied", "model_unavailable", "rate_limited", "provider_unavailable",
                   "provider_rejected", "invalid_arguments"}
EVENT_STATES = TASK_STATES | PROVIDER_ERRORS | {"ok", "denied", "approved", "requested", "PENDING", "QUEUED",
                                               "BOOKED", "SUBMITTED", "waiting", "deduplicated"}
EVENT_SUMMARIES = {
    "agent": "Specialist selected.", "approval": "Approval activity recorded.",
    "document_refused": "Synthetic document validation refused the upload.",
    "evidence_refused": "Local evidence extraction refused.", "fallback": "Deterministic workflow selected.",
    "fraud": "Sandbox fraud policy held the action.", "intent": "Demo goal received.",
    "model": "Provider response recorded.", "plan": "Eligible actions planned.", "replan": "Plan updated.",
    "retry": "Temporary tool failure. Retry scheduled.", "session": "Sandbox session signed out.",
    "task_state": "Task state changed.", "tool_call": "Sandbox tool started.",
    "tool_result": "Sandbox tool result recorded.", "verification": "Sandbox verification recorded.",
}
ACCOUNT_NAMES = {*ACCOUNTS, ADMIN_ROLE}


class ApiRequestMetrics:
    """Process-local counters for mobile API requests, with no request data retained."""

    def __init__(self):
        self.lock = Lock()
        self.requests = self.client_errors = self.server_errors = 0
        self.total_ms = 0.0

    def add(self, status: int, elapsed_ms: float):
        with self.lock:
            self.requests += 1
            self.client_errors += 400 <= status < 500
            self.server_errors += status >= 500
            self.total_ms += elapsed_ms

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "requests": self.requests, "client_errors": self.client_errors, "server_errors": self.server_errors,
                "mean_latency_ms": round(self.total_ms / self.requests, 2) if self.requests else None,
            }


class MeasureSandboxApi:
    def __init__(self, app, prefix: str, metrics: ApiRequestMetrics):
        self.app = app
        self.prefix = prefix + "/"
        self.metrics = metrics

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if (scope["type"] != "http" or not path.startswith(self.prefix)
                or path.startswith(self.prefix + "admin/") or path == self.prefix + "health"):
            await self.app(scope, receive, send)
            return

        started = monotonic()
        status = None

        async def measure(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, measure)
        except Exception:
            status = status or 500
            raise
        finally:
            if status is not None:
                self.metrics.add(status, (monotonic() - started) * 1000)


@admin_assets.get("/admin")
@admin_assets.get("/admin/")
def admin_page():
    return FileResponse(ASSETS / "index.html", media_type="text/html", headers=PAGE_HEADERS)


@admin_assets.get("/admin/assets/dashboard.js")
def dashboard_script():
    return FileResponse(ASSETS / "dashboard.js", media_type="text/javascript")


@admin_assets.get("/admin/assets/dashboard.css")
def dashboard_styles():
    return FileResponse(ASSETS / "dashboard.css", media_type="text/css")


def allowed(value, choices):
    return value if isinstance(value, str) and value in choices else None


def integer(value):
    return value if type(value) is int and value >= 0 else None


def model_id(value):
    if isinstance(value, str) and not value.startswith("gsk_") and re.fullmatch(r"[\w./-]{1,100}", value, re.ASCII):
        return value
    return None


def denial_reason(summary):
    if summary.startswith("Permission ") and summary.endswith(" is missing, expired, or revoked."):
        return "Required permission is missing, expired, or revoked."
    return {
        "The task session expired or signed out. Sign in and resume.": "Task session expired or signed out.",
        "Agent access is paused in Privacy & Security.": "Account agent access is paused.",
        "This specialist is unavailable for your account role.": "Specialist unavailable for this role.",
        "This permission is unavailable for your account role.": "Permission unavailable for this role.",
        "This task is not active.": "Task is inactive.",
        "The task reached its tool-call limit.": "Task tool-call limit reached.",
        "The booking needs a fresh approval.": "Fresh approval required.",
        "The loan application needs a fresh approval.": "Fresh approval required.",
    }.get(summary, "Denied by sandbox policy.")


def event_snapshot(row):
    # Build from known codes and labels. Stored summaries and tool payloads can contain user data.
    data = row.data if isinstance(row.data, dict) else {}
    result = data.get("result")
    tool_risk = result.get("risk_level") if isinstance(result, dict) else None
    decision = allowed(data.get("decision"), {"allow", "deny"})
    kind = allowed(row.kind, EVENT_SUMMARIES.keys() | {"policy", "permission"}) or "activity"
    summary = EVENT_SUMMARIES.get(kind, "Sandbox activity recorded.")
    if kind == "policy":
        summary = denial_reason(row.summary) if decision == "deny" else "Sandbox policy permitted the action."
    if kind == "permission":
        summary = {True: "Permission granted.", False: "Permission revoked."}.get(
            data.get("granted") if type(data.get("granted")) is bool else None, "Account access settings changed.",
        )
    provider = allowed(data.get("provider"), {"groq"}) if kind == "model" else None
    return {
        "id": row.id, "task_id": row.task_id, "account": allowed(row.owner, ACCOUNT_NAMES), "kind": kind,
        "timestamp": iso(row.timestamp), "summary": summary,
        "tool": allowed(data.get("tool"), TOOLS.keys() | {"payment.list", "evidence.ocr", "evidence.voice",
                                                         "loan.catalog", "loan.document", "loan.draft",
                                                         "loan.approval_token", "loan.submit", "loan.verify"}),
        "status": allowed(data.get("status") or data.get("state"), EVENT_STATES),
        "decision": decision, "scope": allowed(data.get("scope"), {scope for scopes in SCOPES.values() for scope in scopes}),
        "agent": allowed(data.get("agent"), SCOPES.keys() | {"master"}), "provider": provider,
        "model": model_id(data.get("model")) if provider else None,
        "phase": allowed(data.get("phase"), {"route", "step"}),
        "risk": allowed(data.get("risk_level") or tool_risk, {"LOW", "MEDIUM", "HIGH", "CRITICAL"}),
        "latency_ms": integer(data.get("latency_ms")), "total_tokens": integer(data.get("total_tokens")),
        "reason": allowed(data.get("reason"), PROVIDER_ERRORS | {"offline", "input_refused"}),
        "action": allowed(data.get("action"), {"pause", "resume", "cancel", "decline", "loan.submit"}),
        "attempt": integer(data.get("attempt")),
    }


def provider_usage(events):
    usage = {}
    for row in events:
        event = event_snapshot(row)
        if event["model"] and event["status"] in PROVIDER_ERRORS | {"ok"}:
            usage.setdefault((event["provider"], event["model"]), []).append(row)
    snapshots = []
    for (provider, model), rows in usage.items():
        entry = {
            "provider": provider, "model": model, "last_status": rows[0].data["status"],
            "last_seen": iso(rows[0].timestamp), "calls": len(rows),
            "errors": sum(row.data["status"] != "ok" for row in rows),
        }
        for metric in ("prompt_tokens", "completion_tokens", "total_tokens", "latency_ms"):
            values = [value for row in rows if (value := integer(row.data.get(metric))) is not None]
            if metric == "latency_ms":
                entry["average_latency_ms"] = round(sum(values) / len(values), 2) if values else None
            else:
                entry[metric] = sum(values) if values else None
        snapshots.append(entry)
    return snapshots


def task_snapshot(task, master_states):
    info = execution(task)
    provider = allowed(info.get("provider"), {"groq", "local"})
    return {
        "id": task.id, "account": allowed(task.owner, ACCOUNT_NAMES), "agent": task.agent,
        "state": master_states.get(task.id, task.state),
        "tool_calls": task.calls, "updated": iso(task.updated), "provider": provider,
        "model": model_id(info.get("model")) if provider == "groq" else None,
        "fallback": allowed(info.get("fallback"), PROVIDER_ERRORS | {"offline", "input_refused"}),
    }


def approval_snapshot(approval, owner, agent, state, now):
    if approval.used:
        status = "used"
    elif approval.expires <= now:
        status = "expired"
    elif state in {"cancelled", "failed", "verified", "handoff", "pending"}:
        status = "closed"
    else:
        status = "approved" if approval.accepted else "waiting"
    return {"task_id": approval.task_id, "account": allowed(owner, ACCOUNT_NAMES), "agent": agent,
            "expires": iso(approval.expires), "status": status}


def overview_snapshot(db, now, model, api_metrics=None, *, worker_mode="manual"):
    tasks = db.query(Task).order_by(Task.updated.desc(), Task.id).limit(TABLE_LIMIT).all()
    recent_by_agent = Counter(task.agent for task in tasks)
    events = db.query(Activity).order_by(Activity.id.desc())
    latest = lambda *conditions: events.filter(*conditions).limit(EVENT_LIMIT).all()
    records = db.query(SandboxAction.reference, SandboxAction.owner, SandboxAction.kind, SandboxAction.status)
    records = records.order_by(SandboxAction.status.in_(("PENDING", "QUEUED")).desc(), SandboxAction.reference)
    records_by_kind = {kind: [
        {"reference": reference, "account": allowed(owner, ACCOUNT_NAMES), "kind": kind, "status": status}
        for reference, owner, kind, status in records.filter(SandboxAction.kind == kind).limit(TABLE_LIMIT)
    ] for kind in RECORD_KINDS}
    action_counts = dict(db.query(SandboxAction.kind, func.count()).group_by(SandboxAction.kind).all())

    active_approval = (Approval.used.is_(False) & (Approval.expires > now)
                       & Task.state.in_(("awaiting_approval", "queued", "paused", "blocked")))
    approvals = db.query(Approval, Task.owner, Task.agent, Task.state).join(Task, Task.id == Approval.task_id).order_by(
        active_approval.desc(), Approval.expires.desc(),
    ).limit(TABLE_LIMIT).all()
    by_agent = defaultdict(Counter)
    for agent, state, count in db.query(Task.agent, Task.state, func.count()).group_by(Task.agent, Task.state):
        by_agent[agent][state] = count
    master_states = {}
    for master in db.query(Task).filter_by(agent="master"):
        state, _, _ = coordinated_state(children_for(db, master))
        master_states[master.id] = state
        by_agent["master"][master.state] -= 1
        by_agent["master"][state] += 1
    counts = Counter()
    for states in by_agent.values():
        counts.update(states)
    state_counts = {
        "total": sum(counts.values()), "active": counts["queued"], "completed": counts["verified"],
        "pending": sum(counts[state] for state in PENDING_STATES), "cancelled": counts["cancelled"],
        "blocked": counts["blocked"], "failed": counts["failed"], "awaiting_approval": counts["awaiting_approval"],
        "cases": sum(action_counts.get(kind, 0) for kind in CASE_KINDS),
    }
    status = Activity.data["status"].as_string()
    elapsed = Activity.data["latency_ms"].as_integer()
    measured = case((func.json_type(Activity.data, "$.latency_ms") == "integer", elapsed))
    performance = {agent: (total, failed, mean) for agent, total, failed, mean in db.query(
        Task.agent, func.count(), func.sum(case((status == "failed", 1), else_=0)), func.avg(measured),
    ).join(Activity, Activity.task_id == Task.id).filter(Activity.kind == "tool_result").group_by(Task.agent)}
    last_activity = dict(db.query(Task.agent, func.max(Activity.timestamp)).join(
        Activity, Activity.task_id == Task.id,
    ).group_by(Task.agent).all())
    agents = []
    for agent, states in sorted(by_agent.items()):
        total, failed, mean = performance.get(agent, (0, 0, None))
        seen = last_activity.get(agent)
        agents.append({
            "agent": agent, "recent_tasks": recent_by_agent[agent], "tasks": sum(states.values()),
            "active": states["queued"], "completed": states["verified"],
            "pending": sum(states[state] for state in PENDING_STATES),
            "failed": states["failed"], "blocked": states["blocked"],
            "tool_results": total, "tool_failures": failed, "mean_tool_latency_ms": round(mean, 2) if mean is not None else None,
            "last_seen": iso(seen) if seen is not None else None,
        })
    return {
        "updated": iso(now), "configured_model": model_id(model), "counts": state_counts, "states": dict(counts),
        "health": {"api": "responding", "storage": "readable", "worker_mode": worker_mode},
        "api_metrics": api_metrics if api_metrics is not None else ApiRequestMetrics().snapshot(),
        "agents": agents, "tasks": [task_snapshot(task, master_states) for task in tasks],
        "usage": provider_usage(latest(Activity.kind == "model")),
        "events": [event_snapshot(row) for row in latest()],
        "tool_history": [event_snapshot(row) for row in latest(Activity.kind.in_(("tool_call", "tool_result")))],
        "policy_denials": [event_snapshot(row) for row in latest(
            Activity.kind == "policy", Activity.data["decision"].as_string() == "deny",
        )],
        "fraud_alerts": [event_snapshot(row) for row in latest(Activity.kind == "fraud")],
        "errors_and_retries": [event_snapshot(row) for row in latest(or_(
            Activity.kind == "retry", status == "failed", Activity.data["state"].as_string() == "failed",
            (Activity.kind == "model") & status.in_(PROVIDER_ERRORS),
        ))],
        "approvals": [approval_snapshot(*row, now) for row in approvals],
        "records": records_by_kind,
        "cases": [entry for kind in CASE_KINDS for entry in records_by_kind[kind]][:TABLE_LIMIT],
    }
