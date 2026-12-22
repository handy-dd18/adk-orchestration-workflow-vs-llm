import os

os.environ["MODEL"] = "stub"
os.environ["STEPS_AUTH"] = "none"
os.environ["STEPS_URL"] = "http://steps"

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_api_wait(monkeypatch):
    from app import steps

    monkeypatch.setattr(steps, "API_SECONDS", 0)
