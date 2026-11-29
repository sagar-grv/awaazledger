"""Durable state for the isolated, single-installation sandbox."""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import os
from pathlib import Path
from time import time
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import JSON, Boolean, Float, Integer, String, UniqueConstraint, create_engine, event, inspect, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.models.transaction import Transaction
from app.models.user import User

IST = ZoneInfo("Asia/Kolkata")
ADMIN_ROLE = "admin"
ACCOUNTS = {
    "consumer": (1, "consumer"),
    "consumer2": (2, "consumer"),
    "merchant": (101, "merchant"),
    "merchant2": (102, "merchant"),
}
SCOPES = {
    "payment": {"transaction.read": "Read your demo transactions and reconcile ledger records"},
    "travel": {"travel.read": "Find and compare sandbox bus fares", "travel.book": "Book a sandbox seat after your approval"},
    "merchant": {"settlement.read": "Compare your demo payments and settlement batches"},
    "loan": {"loan.plan": "Review synthetic loan products and sample documents",
             "loan.submit": "Submit a sandbox loan application after your approval"},
    "support": {"case.write": "File and verify sandbox support cases and handoffs"},
}
ROLES = {"consumer": ("payment", "travel", "loan", "support"), "merchant": ("merchant", "loan", "support")}


def fingerprint(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


class Base(DeclarativeBase):
    pass


class Identity(Base):
    __tablename__ = "sandbox_accounts"
    alias: Mapped[str] = mapped_column(String, primary_key=True)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)


class AccessSession(Base):
    __tablename__ = "sandbox_sessions"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner: Mapped[str] = mapped_column(String, index=True)
    expires: Mapped[float] = mapped_column(Float)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)


class Grant(Base):
    __tablename__ = "sandbox_grants"
    owner: Mapped[str] = mapped_column(String, primary_key=True)
    agent: Mapped[str] = mapped_column(String, primary_key=True)
    scope: Mapped[str] = mapped_column(String, primary_key=True)
    expires: Mapped[float] = mapped_column(Float)


class Task(Base):
    __tablename__ = "sandbox_tasks"
    __table_args__ = (UniqueConstraint("owner", "request_key"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner: Mapped[str] = mapped_column(String, index=True)
    session_id: Mapped[str] = mapped_column(String)
    request_key: Mapped[str] = mapped_column(String)
    request_digest: Mapped[str] = mapped_column(String)
    agent: Mapped[str] = mapped_column(String)
    state: Mapped[str] = mapped_column(String, index=True)
    request: Mapped[dict[str, Any]] = mapped_column(JSON)
    plan: Mapped[list[str]] = mapped_column(JSON)
    context: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    message: Mapped[str] = mapped_column(String)
    step: Mapped[int] = mapped_column(Integer, default=0)
    calls: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[float] = mapped_column(Float)
    run_after: Mapped[float] = mapped_column(Float, index=True)
    suspended_state: Mapped[str | None] = mapped_column(String, nullable=True)


class Activity(Base):
    __tablename__ = "sandbox_activity"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner: Mapped[str] = mapped_column(String, index=True)
    task_id: Mapped[str | None] = mapped_column(String, index=True)
    kind: Mapped[str] = mapped_column(String)
    summary: Mapped[str] = mapped_column(String)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    timestamp: Mapped[float] = mapped_column(Float)


class Approval(Base):
    __tablename__ = "sandbox_approvals"
    task_id: Mapped[str] = mapped_column(String, primary_key=True)
    digest: Mapped[str] = mapped_column(String)
    expires: Mapped[float] = mapped_column(Float)
    token_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    accepted: Mapped[bool] = mapped_column(Boolean, default=False)
    used: Mapped[bool] = mapped_column(Boolean, default=False)


class Evidence(Base):
    __tablename__ = "sandbox_evidence"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner: Mapped[str] = mapped_column(String, index=True)
    fields: Mapped[dict[str, Any]] = mapped_column(JSON)
    expires: Mapped[float] = mapped_column(Float)


class Bus(Base):
    __tablename__ = "sandbox_buses"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    date: Mapped[str] = mapped_column(String, index=True)
    operator: Mapped[str] = mapped_column(String)
    departure: Mapped[str] = mapped_column(String)
    arrival: Mapped[str] = mapped_column(String)
    boarding: Mapped[str] = mapped_column(String)
    fare_paise: Mapped[int] = mapped_column(Integer)
    seats: Mapped[int] = mapped_column(Integer)


class SettlementLine(Base):
    __tablename__ = "sandbox_settlements"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner: Mapped[str] = mapped_column(String, index=True)
    date: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    amount_paise: Mapped[int] = mapped_column(Integer)


class SandboxAction(Base):
    __tablename__ = "sandbox_actions"
    __table_args__ = (UniqueConstraint("owner", "kind", "action_key"),)
    reference: Mapped[str] = mapped_column(String, primary_key=True)
    owner: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    action_key: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON)


class RateLimit(Base):
    __tablename__ = "sandbox_limits"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    window: Mapped[int] = mapped_column(Integer, primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=1)


class SandboxStore:
    def __init__(self, path: Path, credentials: Mapping[str, str], clock=time):
        self.path = path.expanduser().resolve()
        legacy = make_url(settings.DATABASE_URL)
        if legacy.get_backend_name() == "sqlite" and legacy.database:
            if self.path == Path(legacy.database).expanduser().resolve():
                raise ValueError("The sandbox database must be separate from the legacy database")
        self.clock = clock
        self.credentials = {
            alias: fingerprint(code) for alias, code in credentials.items()
            if alias in (*ACCOUNTS, ADMIN_ROLE) and len(code) >= 24
        }
        if len(set(self.credentials.values())) != len(self.credentials):
            raise ValueError("Each sandbox account requires a unique access code")
        self.engine = create_engine(
            URL.create("sqlite", database=str(self.path)),
            connect_args={"timeout": 3, "check_same_thread": False},
            poolclass=NullPool,
        )

        @event.listens_for(self.engine, "connect")
        def configure(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # The database contains session digests and normalized task data.
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        if {"disputes", "consents", "bridge_credits"}.intersection(inspect(self.engine).get_table_names()):
            raise ValueError("The sandbox database cannot contain legacy dispute data")
        os.chmod(self.path, 0o600)
        Base.metadata.create_all(self.engine)
        User.metadata.create_all(self.engine, tables=[User.__table__, Transaction.__table__])
        with self.write() as db:
            for alias, (user_id, role) in ACCOUNTS.items():
                if db.get(Identity, alias) is None:
                    db.add(Identity(alias=alias))
                if db.get(User, user_id) is None:
                    db.add(User(id=user_id, name=f"Demo {role}", mobile_hash=fingerprint(alias), paytm_id=f"sandbox-{alias}"))
            db.flush()
            for ref, user_id, amount in (
                ("700000002000", 1, 2000), ("987654321012", 1, 450), ("112233445566", 1, 120),
                ("700000003000", 2, 3000),
            ):
                if db.query(Transaction).filter_by(utr=ref).first() is None:
                    db.add(Transaction(
                        utr=ref, user_id=user_id, amount=amount, bank="Demo Bank",
                        merchant_id="SANDBOX-STORE", merchant_name="Demo Store", status="FAILED",
                        debited_at=datetime.fromtimestamp(self.clock(), timezone.utc),
                    ))
            today = datetime.fromtimestamp(self.clock(), IST).date()
            for offset in range(15):
                day = (today + timedelta(days=offset)).isoformat()
                for suffix, operator, start, end, boarding, fare in (
                    ("a", "Konkan Demo Bus", "08:15", "11:45", "Swargate", 64500),
                    ("b", "Sahyadri Demo Transit", "10:30", "14:30", "Shivajinagar", 76000),
                    ("c", "Deccan Demo Express", "16:00", "19:15", "Wakad", 92000),
                ):
                    bus_id = f"BUS-{day}-{suffix}"
                    if db.get(Bus, bus_id) is None:
                        db.add(Bus(id=bus_id, date=day, operator=operator, departure=start,
                                   arrival=end, boarding=boarding, fare_paise=fare, seats=3))
            for offset in range(1, 15):
                day = (today - timedelta(days=offset)).isoformat()
                for owner, entries in (
                    ("merchant", (("payment", 120000), ("payment", 85000), ("batch", 180000))),
                    ("merchant2", (("payment", 345000), ("batch", 345000))),
                ):
                    for index, (kind, value) in enumerate(entries):
                        line_id = f"DEMO-{owner.upper()}-{day}-{index + 1}"
                        if db.get(SettlementLine, line_id) is None:
                            db.add(SettlementLine(id=line_id, owner=owner, date=day, kind=kind, amount_paise=value))

    @contextmanager
    def write(self) -> Iterator[Session]:
        with Session(self.engine, expire_on_commit=False) as db:
            # The next tool, a revocation, and an approval are serialized by this DB lock.
            db.execute(text("BEGIN IMMEDIATE"))
            yield db
            db.commit()

    def read(self) -> Session:
        return Session(self.engine)

    def rate_limit(self, key: str, limit: int) -> bool:
        window = int(self.clock() // 60)
        with self.write() as db:
            db.query(RateLimit).filter(RateLimit.window < window - 1).delete()
            row = db.get(RateLimit, (key, window))
            if row is None:
                db.add(RateLimit(key=key, window=window))
                return True
            if row.count >= limit:
                return False
            row.count += 1
            return True


def record(db: Session, owner: str, now: float, kind: str, summary: str, *,
           task: Task | None = None, data: dict[str, Any] | None = None):
    db.add(Activity(
        owner=owner, task_id=task.id if task else None, kind=kind, summary=summary,
        data=data or {}, timestamp=now,
    ))
