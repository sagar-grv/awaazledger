"""Manage the privately provisioned laptop sandbox and its single HTTPS worker."""

import argparse
from contextlib import closing, contextmanager, suppress
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
URL = "https://localhost:8443"
HEALTH = "/api/v1/sandbox/health"
COLLISION_MESSAGE = "Another demo command is using this checkout's state."
ACCOUNTS = ("consumer", "merchant", "admin")
ADMIN_URL = f"{URL}/admin"


class DemoError(Exception):
    pass


def atomic_json(path: Path, value: dict):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        json.dump(value, file)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise DemoError(f"Unable to read {path.name}.") from None


def process_active(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() != 87
        try:
            code = wintypes.DWORD()
            return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
        finally:
            kernel.CloseHandle(handle)

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A terminated detached child may briefly remain a zombie on Linux.
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(") ")[2][0] != "Z"
    except (OSError, IndexError):
        return True


@contextmanager
def command_lock(path: Path):
    with path.open("a+b") as file:
        try:
            if os.name == "nt":
                import msvcrt

                file.seek(0)
                if not file.read(1):
                    file.write(b"\0")
                    file.flush()
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise DemoError(COLLISION_MESSAGE) from None
        # Closing the file releases either type of lock.
        yield


class Demo:
    def __init__(self, directory: Path):
        if directory.is_symlink() or directory.is_junction():
            raise DemoError("Use a regular directory for demo state.")
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.run_file = self.directory / "run.json"
        self.codes_file = self.directory / "codes.json"
        self.database = self.directory / "sandbox.sqlite3"
        self.ca = self.directory / "tls" / "ca.pem"
        self.cert = self.directory / "tls" / "localhost.pem"
        self.key = self.directory / "tls" / "localhost-key.pem"
        self.web = self.directory / "web"

    def provision(self):
        marker = self.directory / "workspace.json"
        identity = {"workspace": str(ROOT)}
        if marker.exists():
            if read_json(marker) != identity:
                raise DemoError("This demo state belongs to another checkout.")
        else:
            atomic_json(marker, identity)
        if not self.codes_file.exists():
            atomic_json(self.codes_file, {account: secrets.token_urlsafe(32) for account in ACCOUNTS})
        self.codes()
        print(f"Demo state ready at {self.directory}")

    def codes(self):
        if read_json(self.directory / "workspace.json") != {"workspace": str(ROOT)}:
            raise DemoError("This demo state belongs to another checkout.")
        codes = read_json(self.codes_file)
        if not isinstance(codes, dict) or set(codes) not in (set(ACCOUNTS), {"consumer", "merchant"}) or any(
            not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", code)
            for code in codes.values()
        ) or len(set(codes.values())) != len(codes):
            raise DemoError("The local account codes are invalid.")
        if "admin" not in codes:
            # Extend an existing installation without rotating its Android access codes.
            codes["admin"] = secrets.token_urlsafe(32)
            atomic_json(self.codes_file, codes)
        return codes

    def show_codes(self):
        if not sys.stdout.isatty():
            raise DemoError("Show access codes in an interactive local terminal.")
        for account, code in self.codes().items():
            print(f"{account.capitalize()} access code  {code}")

    def record(self):
        if not self.run_file.exists():
            return None
        run = read_json(self.run_file)
        if not isinstance(run, dict) or not isinstance(run.get("instance"), str) or not re.fullmatch(
            r"[0-9a-f]{32}", run["instance"],
        ) or not isinstance(run.get("pid"), int) or run["pid"] <= 0:
            raise DemoError("The demo process record is invalid.")
        return run

    def signal_path(self, instance: str, kind: str):
        return self.directory / f"{instance}.{kind}"

    def log_path(self, instance: str):
        return self.directory / "logs" / f"backend-{instance}.log"

    def active(self, run: dict | None):
        return bool(run and not self.signal_path(run["instance"], "stopped").exists() and process_active(run["pid"]))

    def health(self, instance: str):
        try:
            conn = http.client.HTTPSConnection("localhost", 8443, timeout=1.5,
                                               context=ssl.create_default_context(cafile=self.ca))
        except (OSError, ValueError):
            return False
        try:
            conn.request("GET", HEALTH)
            response = conn.getresponse()
            return (
                response.status == 200 and response.getheader("X-Awaaz-Demo-Instance") == instance
                and json.loads(response.read(1024)) == {"status": "ok", "mode": "sandbox", "simulated": True}
            )
        except (OSError, ValueError, http.client.HTTPException):
            return False
        finally:
            conn.close()

    def check_database(self):
        for suffix in ("", "-wal", "-shm", "-journal"):
            path = Path(f"{self.database}{suffix}")
            if path.is_symlink() or path.is_junction() or (path.exists() and (
                not path.is_file() or path.stat().st_nlink != 1
            )):
                raise DemoError(f"The managed SQLite path {path.name} must be a regular unshared file.")

    def start(self):
        previous = self.record()
        if self.active(previous):
            if self.health(previous["instance"]):
                print(f"Already running at {URL}")
                print(f"Admin dashboard  {ADMIN_URL}")
                return
            raise DemoError(f"The managed process is active but unhealthy. See {self.log_path(previous['instance'])}")
        if self.web.is_symlink() or self.web.is_junction() or not (self.web / "index.html").is_file():
            raise DemoError("The mobile web bundle is missing. Run Bootstrap.")
        if not all(p.is_file() for p in (self.ca, self.cert, self.key)):
            raise DemoError("Local HTTPS files are missing. Run Bootstrap with mkcert or supply TLS files.")
        try:
            ssl.create_default_context(cafile=self.ca).load_cert_chain(self.cert, self.key)
        except (OSError, ValueError):
            raise DemoError("The local CA, certificate, and private key could not be loaded.") from None

        self.check_database()
        instance = uuid4().hex
        stop = self.signal_path(instance, "stop")
        stopped = self.signal_path(instance, "stopped")
        env = os.environ.copy()
        for name in list(env):
            if name.startswith("AWAAZ_SANDBOX_") and name.endswith("_CODE"):
                del env[name]
        env.update({f"AWAAZ_SANDBOX_{account.upper()}_CODE": code for account, code in self.codes().items()})
        env.update(
            AWAAZ_SANDBOX_DB=str(self.database), AWAAZ_SANDBOX_WEB_DIR=str(self.web),
            AWAAZ_SANDBOX_TLS_CERT=str(self.cert), AWAAZ_SANDBOX_TLS_KEY=str(self.key),
            AWAAZ_SANDBOX_INSTANCE=instance,
        )
        log_path = self.log_path(instance)
        log_path.parent.mkdir(exist_ok=True)
        detach = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
            if os.name == "nt" else {"start_new_session": True}
        )
        with log_path.open("xb") as log:
            process = subprocess.Popen(
                [sys.executable, str(ROOT / "scripts" / "run_mobile_backend.py"),
                 "--stop-file", str(stop), "--stopped-file", str(stopped)],
                env=env, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **detach,
            )
        try:
            atomic_json(self.run_file, {"instance": instance, "pid": process.pid})
        except OSError:
            stop.touch()
            raise

        deadline = time.monotonic() + 20
        while process.poll() is None and time.monotonic() < deadline:
            if self.health(instance):
                print(f"Ready at {URL}")
                print(f"Admin dashboard  {ADMIN_URL}")
                print(f"Backend log  {log_path}")
                return
            time.sleep(0.25)

        stop.touch()
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=12)
        raise DemoError(f"Local HTTPS sandbox did not start on port 8443. Check the certificate and any port conflict. See {log_path}")

    def status(self, require_running: bool):
        run = self.record()
        if not self.active(run):
            if require_running:
                raise DemoError("The local sandbox is stopped. Run Start.")
            print("Stopped")
            if run:
                print(f"Last backend log  {self.log_path(run['instance'])}")
            return
        if not self.health(run["instance"]):
            raise DemoError(f"Unhealthy. See {self.log_path(run['instance'])}")
        print(f"Running at {URL}")
        print(f"Admin dashboard  {ADMIN_URL}")
        print(f"Backend log  {self.log_path(run['instance'])}")

    def require_stopped(self):
        if self.active(self.record()):
            raise DemoError("Stop the managed sandbox first.")

    def stop(self):
        run = self.record()
        if not self.active(run):
            print("Already stopped")
            return
        self.signal_path(run["instance"], "stop").touch()
        deadline = time.monotonic() + 15
        while self.active(run) and time.monotonic() < deadline:
            time.sleep(0.2)
        if self.active(run):
            raise DemoError(f"Shutdown is still pending. See {self.log_path(run['instance'])}")
        print("Stopped")

    def reset(self):
        self.require_stopped()
        self.codes()
        self.check_database()
        if not self.database.exists():
            print("No sandbox data to reset")
            return
        backups = self.directory / "backups"
        backups.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        backup = backups / f"sandbox-{stamp}-{uuid4().hex[:8]}.sqlite3"
        try:
            with closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)) as source:
                names = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not {"sandbox_accounts", "sandbox_tasks"}.issubset(names) or names.intersection(
                    {"disputes", "consents", "bridge_credits"},
                ):
                    raise DemoError("The database is not an initialized sandbox. It was left intact.")
                with closing(sqlite3.connect(backup)) as target:
                    source.backup(target)
        except sqlite3.Error:
            backup.unlink(missing_ok=True)
            raise DemoError("The sandbox backup failed. The original database was left intact.") from None
        self.database.unlink()
        for suffix in ("-wal", "-shm", "-journal"):
            Path(f"{self.database}{suffix}").unlink(missing_ok=True)
        print(f"Sandbox reset. Backup  {backup}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--require-running", action="store_true")
    parser.add_argument("action", choices=("provision", "codes", "start", "status", "stop", "reset", "require-stopped"))
    args = parser.parse_args()
    try:
        demo = Demo(args.state_dir)
        with command_lock(demo.directory / "lifecycle.lock"):
            if args.action == "status":
                demo.status(args.require_running)
            else:
                action = {"codes": "show_codes"}.get(args.action, args.action.replace("-", "_"))
                getattr(demo, action)()
    except (DemoError, OSError) as exc:
        print(f"AwaazLedger local demo  {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
