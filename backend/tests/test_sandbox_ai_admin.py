"""Exercise Groq's wire protocol with a fake transport and real sandbox tools."""

import json
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.sandbox.store import SandboxStore
from app.sandbox_main import PREFIX, create_app

from tests.test_mobile_sandbox import CODES, PAYMENT, TRAVEL, confirm, drain, events, login, new_task, path, scope

ADMIN_CODE = "sandbox-test-admin-unique-credential"
ADMIN = f"{PREFIX}/admin/overview"
MODEL = "openai/gpt-oss-20b"


@pytest.fixture
def setup_demo(tmp_path):
    def start(respond=None):
        from app.sandbox.groq import GroqPlanner

        requests = []

        def handle(request):
            assert request.url.host == "api.groq.com"
            assert request.headers["Authorization"] == "Bearer test-key"
            body = json.loads(request.content)
            requests.append(body)
            name, args = respond(body)
            if name is None:
                return httpx.Response(429)
            return httpx.Response(200, json={
                "model": MODEL,
                "usage": {"prompt_tokens": 100, "completion_tokens": 15, "total_tokens": 115},
                "choices": [{"message": {"tool_calls": [{
                    "id": f"call_{len(requests)}", "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }]}, "finish_reason": "tool_calls"}],
            })

        planner = GroqPlanner("test-key", transport=httpx.MockTransport(handle)) if respond else None
        store = SandboxStore(tmp_path / "mobile.sqlite3", {**CODES, "admin": ADMIN_CODE})
        store.initialize()
        app = create_app(store, automatic=False, planner=planner)
        return TestClient(app, base_url="http://localhost"), app.state.orchestrator, requests

    return start


def admin_login(api):
    response = api.post(f"{PREFIX}/admin/session", json={"account": "admin", "code": ADMIN_CODE})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['token']}"}


def offered(body):
    return [tool["function"]["name"] for tool in body["tools"]]


def test_multilingual_groq_goal_uses_tools_and_admin_views_same_database(setup_demo):
    def decide(body):
        if offered(body) == ["route_goal"]:
            return "route_goal", {"agent": "payment", "objective": "resolve", "amount_paise": 200000}
        return offered(body)[0], {}

    api, runner, requests = setup_demo(decide)
    consumer, admin = login(api), admin_login(api)
    for agent, permission in (("payment", "transaction.read"), ("support", "case.write")):
        assert scope(api, consumer, agent, permission).status_code == 200
    initial = api.get(ADMIN, headers=admin).json()
    command = "दुकानदार को रकम नहीं मिली, मेरे दो हजार कटे, इसका निपटारा करो"
    task = new_task(api, consumer, command, language="hi")
    drain(runner)
    view = api.get(path(task), headers=consumer).json()
    assert view["execution"]["mode"] == "groq"
    assert view["state"] == "handoff"
    assert view["result"]["case"]["verified"] is True
    assert command in str(requests[0])
    assert any(msg["role"] == "tool" for body in requests[2:] for msg in body["messages"])
    result = api.get(ADMIN, headers=admin).json()
    assert not initial["cases"]
    assert any(row["id"] == task and row["provider"] == "groq" for row in result["tasks"])
    assert any(row["reference"] == view["result"]["case"]["reference"] for row in result["cases"])
    assert any(row["model"] == MODEL and row["total_tokens"] > 0 for row in result["usage"])
    assert any(row["kind"] == "tool_result" and row["latency_ms"] is not None for row in result["events"])
    assert command not in str(result)
    assert "test-key" not in str(result)
    assert "700000002000" not in str(result)


def test_admin_has_separate_login_and_no_consumer_tools(setup_demo):
    api, _, _ = setup_demo()
    consumer, merchant, admin = login(api), login(api, "merchant"), admin_login(api)
    assert api.get("/admin").status_code == 200
    assert api.get(ADMIN).status_code == 401
    assert api.get(ADMIN, headers=consumer).status_code == 403
    assert api.get(ADMIN, headers=merchant).status_code == 403
    assert api.post(f"{PREFIX}/session", json={"account": "admin", "code": ADMIN_CODE}).status_code == 401
    assert api.get(f"{PREFIX}/transactions", headers=admin).status_code == 403
    assert api.post(f"{PREFIX}/tasks", headers=admin, json={"text": PAYMENT, "request_key": uuid4().hex}).status_code == 403
    assert api.post(f"{PREFIX}/admin/logout", headers=admin).status_code == 200
    assert api.get(ADMIN, headers=admin).status_code == 401


def test_groq_cannot_book_without_approval_or_bypass_revocation(setup_demo):
    def decide(body):
        if offered(body) == ["route_goal"]:
            return "route_goal", {"agent": "travel", "objective": "book", "route": "pune_mumbai",
                                  "relative_date": "tomorrow", "budget_paise": 80000}
        return offered(body)[0], {}

    api, runner, requests = setup_demo(decide)
    auth = login(api)
    assert scope(api, auth, "travel", "travel.read").status_code == 200
    assert scope(api, auth, "travel", "travel.book").status_code == 200
    task = new_task(api, auth, TRAVEL)
    drain(runner)
    quote = api.get(path(task), headers=auth).json()
    assert quote["state"] == "awaiting_approval"
    assert all("book_travel" not in offered(body) for body in requests)
    assert confirm(api, auth, task, quote["quote"]).status_code == 200
    assert scope(api, auth, "travel", "travel.book", False).status_code == 200
    drain(runner)
    assert api.get(path(task), headers=auth).json()["state"] == "blocked"
    assert not any(event["data"].get("tool") == "travel.book" and event["kind"] == "tool_call"
                   for event in events(api, auth, task))


def test_provider_outage_records_distinct_offline_mode(setup_demo):
    api, runner, _ = setup_demo(lambda _: (None, {}))
    auth = login(api)
    assert scope(api, auth, "payment", "transaction.read").status_code == 200
    assert scope(api, auth, "support", "case.write").status_code == 200
    task = new_task(api, auth, PAYMENT)
    drain(runner)
    view = api.get(path(task), headers=auth).json()
    assert view["execution"]["mode"] == "deterministic"
    assert view["execution"]["fallback"] == "rate_limited"
    assert view["state"] == "handoff"


def test_unknown_model_action_fails_closed(setup_demo):
    def decide(body):
        if offered(body) == ["route_goal"]:
            return "route_goal", {"agent": "payment", "objective": "resolve", "amount_paise": 200000}
        return "send_money", {"amount_paise": 200000}

    api, runner, _ = setup_demo(decide)
    auth = login(api)
    scope(api, auth, "payment", "transaction.read")
    scope(api, auth, "support", "case.write")
    task = new_task(api, auth, PAYMENT)
    drain(runner)
    assert api.get(path(task), headers=auth).json()["state"] == "failed"
    assert all(event["kind"] != "tool_call" for event in events(api, auth, task))

def test_payment_replan_can_report_findings_without_filing(setup_demo):
    def decide(body):
        if offered(body) == ["route_goal"]:
            return "route_goal", {"agent": "payment", "objective": "resolve", "amount_paise": 200000}
        if "report_findings" in offered(body):
            return "report_findings", {}
        return offered(body)[0], {}

    api, runner, _ = setup_demo(decide)
    auth = login(api)
    assert scope(api, auth, "payment", "transaction.read").status_code == 200
    assert scope(api, auth, "support", "case.write").status_code == 200
    task = new_task(api, auth, PAYMENT)
    drain(runner)
    view = api.get(path(task), headers=auth).json()
    assert view["state"] == "pending"
    assert view["result"]["payment"]["debit_confirmed"]
    assert "case" not in view["result"]
    assert any(row["kind"] == "replan" for row in events(api, auth, task))


def test_travel_comparison_verifies_fares_without_requesting_booking(setup_demo):
    def decide(body):
        if offered(body) == ["route_goal"]:
            return "route_goal", {"agent": "travel", "objective": "compare", "route": "pune_mumbai",
                                  "relative_date": "tomorrow", "budget_paise": 80000}
        return offered(body)[0], {}

    api, runner, _ = setup_demo(decide)
    auth = login(api)
    assert scope(api, auth, "travel", "travel.read").status_code == 200
    task = new_task(api, auth, TRAVEL)
    drain(runner)
    view = api.get(path(task), headers=auth).json()
    assert view["state"] == "verified"
    assert view["quote"] is None
    assert len(view["result"]["travel_options"]) == 2


def test_credential_input_never_reaches_groq(setup_demo):
    api, runner, requests = setup_demo(lambda _: pytest.fail("Sensitive input reached the provider"))
    auth = login(api)
    task = new_task(api, auth, "Please help, my OTP is 987654")
    drain(runner)
    view = api.get(path(task), headers=auth).json()
    assert view["state"] == "needs_input"
    assert view["execution"]["fallback"] == "input_refused"
    assert not requests
