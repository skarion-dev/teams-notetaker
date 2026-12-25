import os

import pytest
from fastapi.testclient import TestClient

from cortex import store
from cortex.api import app

TOKEN = "a" * 32
HEAD = {"Authorization": "Bearer " + TOKEN}
INGEST_HEAD = {"Authorization": "Bearer " + "b" * 32}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CORTEX_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("CORTEX_ADMIN_TOKEN", TOKEN)
    monkeypatch.setenv("CORTEX_INGEST_TOKEN", "b" * 32)
    for name in ("CORTEX_LLM_MODEL", "CORTEX_EMBED_MODEL", "CORTEX_MAX_UPLOAD_MB", "CORTEX_DIARIZATION_MODEL"):
        monkeypatch.delenv(name, raising=False)
    # A developer's .env holds real tenant settings; no test may pick them up.
    for name in [n for n in os.environ if n.startswith(("GRAPH_", "CORTEX_SIGNIN_", "CORTEX_PUBLIC_URL"))]:
        monkeypatch.delenv(name)
    store.init()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
