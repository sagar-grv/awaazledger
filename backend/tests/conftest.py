"""Test configuration and fixtures for AwaazLedger tests."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import pytest

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

scripts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "scripts"))
if scripts_dir not in sys.path:
    sys.path.insert(0, scripts_dir)

# The legacy seed drops tables. Bind it to a new database before the app is imported.
_database_directory = TemporaryDirectory(prefix="awaaz-pytest-")
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_database_directory.name) / 'legacy.sqlite3').as_posix()}"

from seed_db import seed
from app.db.session import SessionLocal, engine


@pytest.fixture(scope="session", autouse=True)
def setup_test_db():
    """Ensure database has fresh seed data before running test suite."""
    seed()
    try:
        yield
    finally:
        engine.dispose()


@pytest.fixture
def db_session():
    """Provides a transactional database session for tests."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
