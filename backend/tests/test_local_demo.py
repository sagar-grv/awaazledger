"""Regression checks for the offline launcher and its private sandbox boundary."""

from contextlib import closing
import importlib.util
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from app.sandbox.store import SandboxStore
from app.sandbox_main import create_app

CONTROLLER = Path(__file__).resolve().parents[2] / "scripts" / "local_demo.py"
spec = importlib.util.spec_from_file_location("local_demo", CONTROLLER)
local_demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local_demo)


@pytest.fixture
def demo(tmp_path):
    state = local_demo.Demo(tmp_path / "local demo")
    state.provision()
    return state


def test_provision_reuses_three_unique_codes_and_status_is_redacted(demo, capsys):
    original = demo.codes()
    demo.provision()
    assert demo.codes() == original
    assert set(original) == {"consumer", "merchant", "admin"}
    assert len(set(original.values())) == 3
    demo.status(require_running=False)
    output = capsys.readouterr().out
    assert all(code not in output for code in original.values())



def test_codes_upgrade_preserves_existing_mobile_login(demo):
    original = demo.codes()
    mobile_codes = {account: original[account] for account in ("consumer", "merchant")}
    local_demo.atomic_json(demo.codes_file, mobile_codes)
    upgraded = demo.codes()
    assert all(upgraded[account] == code for account, code in mobile_codes.items())
    assert upgraded["admin"] not in mobile_codes.values()
    assert demo.codes() == upgraded

def test_reset_backs_up_only_initialized_sandbox(demo, tmp_path):
    legacy = tmp_path / "awaazledger.db"
    legacy.write_bytes(b"untouched legacy fixture")
    store = SandboxStore(demo.database, demo.codes())
    store.initialize()
    with store.read() as db:
        users = db.execute(text("SELECT count(*) FROM sandbox_accounts")).scalar_one()
    demo.reset()
    assert not demo.database.exists()
    assert legacy.read_bytes() == b"untouched legacy fixture"
    assert len(demo.codes()) == 3
    (backup,) = (demo.directory / "backups").glob("*.sqlite3")
    with closing(sqlite3.connect(backup)) as db:
        assert db.execute("SELECT count(*) FROM sandbox_accounts").fetchone()[0] == users


def test_reset_rejects_legacy_schema(demo):
    with closing(sqlite3.connect(demo.database)) as db:
        db.execute("create table disputes (id integer)")
        db.commit()
    original = demo.database.read_bytes()
    with pytest.raises(local_demo.DemoError, match="not an initialized sandbox"):
        demo.reset()
    assert demo.database.read_bytes() == original
    assert not list((demo.directory / "backups").glob("*.sqlite3"))


def test_reset_rejects_an_alias_to_another_database(demo, tmp_path):
    original = tmp_path / "awaazledger.db"
    original.write_bytes(b"legacy data")
    demo.database.hardlink_to(original)
    with pytest.raises(local_demo.DemoError, match="regular unshared file"):
        demo.reset()
    assert original.read_bytes() == b"legacy data"


def test_stop_uses_only_the_recorded_run_signal(demo, monkeypatch):
    instance = "a" * 32
    local_demo.atomic_json(demo.run_file, {"instance": instance, "pid": 54321})
    monkeypatch.setattr(local_demo, "process_active", lambda pid: pid == 54321)
    assert demo.active(demo.record())
    with pytest.raises(local_demo.DemoError, match="Stop the managed sandbox"):
        demo.reset()
    other = demo.signal_path("b" * 32, "stop")

    def finish_shutdown(_seconds):
        assert demo.signal_path(instance, "stop").is_file()
        demo.signal_path(instance, "stopped").touch()

    monkeypatch.setattr(local_demo.time, "sleep", finish_shutdown)
    demo.stop()
    assert not other.exists()
    assert not demo.active(demo.record())


def test_bundled_web_does_not_shadow_authenticated_api(tmp_path):
    web = tmp_path / "site"
    web.mkdir()
    (web / "index.html").write_text("<h1>Demo bundle</h1>", encoding="utf-8")
    store = SandboxStore(tmp_path / "sandbox.sqlite3", {})
    store.initialize()
    client = TestClient(
        create_app(store, automatic=False, web_dir=web, instance="local-instance"),
        base_url="https://localhost:8443",
    )
    assert "Demo bundle" in client.get("/").text
    assert client.get("/api/v1/sandbox/health").headers["X-Awaaz-Demo-Instance"] == "local-instance"
    assert client.get("/api/v1/sandbox/tasks").status_code == 401
    assert client.get("/api/v1/ingest/demo-users").status_code == 404
    assert client.get("/codes.json").status_code == 404


def test_sandbox_timezone_is_available_without_os_zoneinfo():
    # Windows Python does not provide the system IANA timezone database.
    result = subprocess.run(
        [sys.executable, "-c", (
            "from datetime import datetime, timedelta; "
            "from app.sandbox.store import IST; "
            "assert datetime(2026, 1, 1, tzinfo=IST).utcoffset() == timedelta(hours=5, minutes=30)"
        )],
        cwd=CONTROLLER.parents[1] / "backend",
        env={**os.environ, "PYTHONTZPATH": ""},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
