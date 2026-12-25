"""Postgres-backed test fixtures (isolated transactions, seeded catalog).

TEST_DATABASE_URL is read from the environment or backend/.env (gitignored);
no database credentials are hardcoded in tracked files. Never touches unrelated
databases. If the test DB is not configured or unavailable, DB tests skip while
pure unit tests still run.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.main import app
from app.models import Base
from app.seed import seed

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL") or settings.TEST_DATABASE_URL


@pytest.fixture(scope="session")
def db_engine():
    if not TEST_DATABASE_URL:
        pytest.skip(
            "Set TEST_DATABASE_URL in backend/.env or the environment to run DB tests"
        )
    try:
        engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
        with engine.connect() as conn:
            conn.execute(__import__("sqlalchemy").text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"Test PostgreSQL database unavailable: {exc}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed(session, settings.dataset_path)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    # 13:00 IST: within both 10:00-23:00 and 18:00-02:00? No: 13:00 is inside 10:00-23:00.
    monkeypatch.setattr(settings, "CLOCK_OVERRIDE_ISO", "2026-06-15T13:00:00+05:30")
    yield


@pytest.fixture()
def db_session(db_engine) -> Iterator[Session]:
    with db_engine.connect() as connection:
        trans = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            trans.rollback()
            connection.close()


@pytest.fixture()
def client(db_session) -> Iterator[TestClient]:
    def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def eval_headers(
    client: TestClient,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: float | None = None,
) -> dict[str, str]:
    payload = {"diet": diet, "allergens": allergens or [], "city": city}
    if budget is not None:
        payload["budget"] = budget
    resp = client.post("/api/eval/token", json=payload)
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}
