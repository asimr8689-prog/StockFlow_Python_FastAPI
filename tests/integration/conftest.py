"""Integration-test fixtures.

* Uses a dedicated PostgreSQL database (``TEST_DATABASE_URL``; the name must end in ``_test``).
  It is created if missing, wiped and migrated with Alembic (``upgrade head``) once per test
  session, so the real migration is exercised on every run.
* Every test starts from empty tables (TRUNCATE ... RESTART IDENTITY).
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.session import SessionLocal, engine
from app.main import app
from app.models import User, Warehouse
from app.models.enums import UserRole
from tests import factories

# Set by tests/conftest.py from TEST_DATABASE_URL before the app was imported.
TEST_DATABASE_URL = os.environ["DATABASE_URL"]

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _prepare_database() -> None:
    url = make_url(TEST_DATABASE_URL)
    if not (url.database or "").endswith("_test"):
        raise RuntimeError(
            f"Refusing to run tests against '{url.database}': the database name must end in "
            "'_test' so that production or development data can never be wiped."
        )
    admin_engine = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        exists = conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
        )
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin_engine.dispose()

    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))

    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option(
        "sqlalchemy.url", url.render_as_string(hide_password=False).replace("%", "%%")
    )
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")


@pytest.fixture(scope="session", autouse=True)
def _database() -> Iterator[None]:
    _prepare_database()
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean_tables() -> Iterator[None]:
    yield
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture
def db() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


# --- Users & auth ----------------------------------------------------------------------------


@pytest.fixture
def warehouse_a(db: Session) -> Warehouse:
    return factories.create_warehouse(db, code="WH-A", name="Main Warehouse")


@pytest.fixture
def warehouse_b(db: Session) -> Warehouse:
    return factories.create_warehouse(db, code="WH-B", name="Overflow Warehouse")


@pytest.fixture
def admin(db: Session) -> User:
    return factories.create_user(db, "admin@example.com", UserRole.ADMIN)


@pytest.fixture
def manager(db: Session) -> User:
    return factories.create_user(db, "manager@example.com", UserRole.INVENTORY_MANAGER)


@pytest.fixture
def staff(db: Session, warehouse_a: Warehouse) -> User:
    return factories.create_user(db, "staff@example.com", UserRole.STAFF, warehouses=[warehouse_a])


@pytest.fixture
def admin_headers(db: Session, admin: User) -> dict[str, str]:
    return factories.auth_headers(db, admin)


@pytest.fixture
def manager_headers(db: Session, manager: User) -> dict[str, str]:
    return factories.auth_headers(db, manager)


@pytest.fixture
def staff_headers(db: Session, staff: User) -> dict[str, str]:
    return factories.auth_headers(db, staff)
