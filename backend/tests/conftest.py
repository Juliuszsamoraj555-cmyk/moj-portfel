import os
import sys
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(__file__).parent / ".test.db")
os.environ["MARKET_DATA_PROVIDER"] = "offline"
os.environ["ENABLE_SCHEDULER"] = "0"
os.environ["SECRET_KEY"] = "test"
os.environ["FRONTEND_DIST"] = "/nonexistent"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.db import Base, engine, init_db
    from app.main import app
    from app.services import portfolio

    Base.metadata.drop_all(engine)
    init_db()
    portfolio._cache.clear()
    with TestClient(app) as c:
        r = c.post("/api/auth/setup", json={"password": "tajnehaslo"})
        assert r.status_code == 200, r.text
        yield c
