"""Verify the operations API against the same records as the mobile API."""

from app.sandbox.store import Activity, SandboxAction
from app.sandbox_main import PREFIX

from tests.test_mobile_sandbox import PAYMENT, SETTLEMENT, confirm, drain, login, new_task, path, ready_to_book, scope
from tests.test_sandbox_ai_admin import ADMIN, admin_login, setup_demo


def test_api_measurements_count_completed_mobile_requests_and_exclude_polling(setup_demo):
    api, _, _ = setup_demo()
    admin = admin_login(api)
    snapshot = api.get(ADMIN, headers=admin).json()
    assert snapshot["health"] == {"api": "responding", "storage": "readable", "worker_mode": "manual"}
    assert snapshot["api_metrics"]["requests"] == 0
    auth = login(api)
    assert api.get(f"{PREFIX}/tasks", headers=auth).status_code == 200
    assert api.get(f"{PREFIX}/tasks/missing", headers=auth).status_code == 404
    assert api.get(f"{PREFIX}/health").status_code == 200

    measurements = api.get(ADMIN, headers=admin).json()["api_metrics"]
    assert measurements == api.get(ADMIN, headers=admin).json()["api_metrics"]
    assert measurements["requests"] == 3
    assert measurements["client_errors"] == 1
    assert measurements["server_errors"] == 0
    assert measurements["mean_latency_ms"] > 0


def test_operations_lists_real_cases_bookings_approvals_and_policy_events(setup_demo):
    api, runner, _ = setup_demo()
    admin, consumer, merchant = admin_login(api), login(api), login(api, "merchant")
    scope(api, consumer, "payment", "transaction.read")
    scope(api, consumer, "support", "case.write")
    payment = new_task(api, consumer, PAYMENT)
    scope(api, merchant, "merchant", "settlement.read")
    scope(api, merchant, "support", "case.write")
    merchant_task = new_task(api, merchant, SETTLEMENT)
    travel, waiting = ready_to_book(api, consumer, runner)

    before = api.get(ADMIN, headers=admin).json()
    assert before["counts"]["awaiting_approval"] == 1
    assert before["approvals"][0]["task_id"] == travel
    assert before["approvals"][0]["status"] == "waiting"
    assert before["records"]["booking"] == []

    assert confirm(api, consumer, travel, waiting["quote"]).status_code == 200
    drain(runner)
    scope(api, consumer, "payment", "transaction.read", False)
    denied = new_task(api, consumer, PAYMENT)
    drain(runner)
    after = api.get(ADMIN, headers=admin).json()

    for task, auth, kind, result_key in (
        (payment, consumer, "payment_case", "case"),
        (payment, consumer, "handoff", "handoff"),
        (merchant_task, merchant, "settlement_case", "case"),
        (travel, consumer, "booking", "booking"),
    ):
        receipt = api.get(path(task), headers=auth).json()["result"][result_key]
        assert after["records"][kind][0]["reference"] == receipt["reference"]
        assert after["records"][kind][0]["status"] == receipt["status"]
    assert after["counts"]["completed"] == 1
    assert after["counts"]["pending"] == 2
    assert after["counts"]["blocked"] == 1
    assert after["counts"]["awaiting_approval"] == 0
    assert any(row["task_id"] == denied and row["scope"] == "transaction.read" for row in after["policy_denials"])
    assert any(row["task_id"] == travel and row["tool"] == "travel.book" for row in after["tool_history"])
    travel_agent = next(row for row in after["agents"] if row["agent"] == "travel")
    assert travel_agent["tool_failures"] == 0
    assert travel_agent["tool_results"] == 3
    assert travel_agent["mean_tool_latency_ms"] >= 0


def test_admin_audit_hides_raw_data_even_for_legacy_or_malformed_events(setup_demo):
    api, runner, _ = setup_demo()
    admin, consumer = admin_login(api), login(api)
    secret = "gsk_private-opaque-test-value"
    with runner.store.write() as db:
        db.add(Activity(
            owner="consumer", kind="tool_result", summary=f"Raw result {secret}",
            timestamp=runner.store.clock(), data={
                "tool": "payment.search", "input": {"secret": secret}, "status": secret,
                "result": {"risk_level": [], "raw": secret}, "reason": secret, "model": secret,
            },
        ))
        db.add(Activity(owner="consumer", kind="model", summary=secret, timestamp=runner.store.clock(), data={}))
        db.add(SandboxAction(reference="DEMO-LOAN-1234567890ABCDEF", owner="consumer", kind="loan_application",
                             action_key=secret, status="SUBMITTED", evidence={"applicant": secret}))

    assert api.get(ADMIN, headers=consumer).status_code == 403
    snapshot = api.get(ADMIN, headers=admin).json()
    assert secret not in str(snapshot)
    assert snapshot["records"]["loan_application"] == [{
        "reference": "DEMO-LOAN-1234567890ABCDEF", "account": "consumer", "kind": "loan_application", "status": "SUBMITTED",
    }]
    assert snapshot["usage"] == []


def test_alert_panels_use_persisted_event_types(setup_demo):
    api, runner, _ = setup_demo()
    admin = admin_login(api)
    with runner.store.write() as db:
        for kind, data in (
            ("fraud", {"decision": "deny", "risk_level": "HIGH"}),
            ("retry", {"attempt": 2}),
            ("tool_result", {"tool": "payment.search", "status": "failed"}),
            ("model", {"provider": "groq", "model": "openai/gpt-oss-20b", "status": "ok", "latency_ms": 123}),
        ):
            db.add(Activity(owner="consumer", kind=kind, summary="Synthetic audit fixture",
                            timestamp=runner.store.clock(), data=data))

    snapshot = api.get(ADMIN, headers=admin).json()
    assert [(event["kind"], event["risk"]) for event in snapshot["fraud_alerts"]] == [("fraud", "HIGH")]
    assert [(event["kind"], event["attempt"]) for event in snapshot["errors_and_retries"]] == [
        ("tool_result", None), ("retry", 2),
    ]
    assert snapshot["usage"][0]["average_latency_ms"] == 123
    assert snapshot["usage"][0]["total_tokens"] is None
