"""Fixtures of this project. `running_project` installs and starts it from project.toml.

`demo_project` starts a second instance of the same install in demo mode (BOOKING_DEMO=1), with the test clock, on
its own port.
"""

import time
from dataclasses import replace
from pathlib import Path

import pytest

from lib.client import auth_headers, client as make_client
from lib.server import load_project, project_fixture, start

PROJECT = load_project(Path(__file__).parent)
running_project = project_fixture(PROJECT)

DEMO_PROJECT = replace(PROJECT, port=18011, env={**PROJECT.env, "BOOKING_DEMO": "1"})
# Demo mode checks every 30 seconds whether the daily reset time (04:00 America/Chicago) has come.
DAILY_CHECK_SECONDS = 30
# The demo instance's test clock is first moved to this reset time, so the daily reset runs once and the next one
# is due a day later. Tests use earlier dates, so the daily reset never runs in the middle of them.
PARKED_RESET = "2099-01-01T04:00"


def wait_for_reset(http, at: str, timeout: float = DAILY_CHECK_SECONDS + 10) -> bool:
    """Waits until the demo data has been written at `at` (its log entries carry that time)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        logs = http.get("/logs", params={"type": "resource.added"}).json()["contents"]
        if logs and all(entry["at"] == f"{at}:00" for entry in logs):
            return True
        time.sleep(1)
    return False


@pytest.fixture(scope="session")
def demo_project(running_project, tmp_path_factory):
    with start(DEMO_PROJECT, running_project.installation, tmp_path_factory.mktemp("mao-booking-demo")) as running:
        with make_client(running.base_url, auth_headers(DEMO_PROJECT)) as http:
            assert http.put("/test/clock", json={"now": PARKED_RESET}).status_code == 200
            assert wait_for_reset(http, PARKED_RESET), "the daily reset did not run after the clock passed 04:00"
        yield running


@pytest.fixture
def demo_client(demo_project):
    """An admin client of the demo instance, with the test clock at a Monday morning and fresh demo data."""
    with make_client(demo_project.base_url, auth_headers(DEMO_PROJECT)) as http:
        assert http.put("/test/clock", json={"now": "2026-12-07T09:00"}).status_code == 200
        assert http.post("/demo/reset").status_code == 200
        yield http


@pytest.fixture
def demo_anonymous(demo_project):
    with make_client(demo_project.base_url) as http:
        yield http


@pytest.fixture
def wait_for_demo_reset():
    """wait_for_reset(http, at): test modules cannot import this conftest (pytest's importlib mode)."""
    return wait_for_reset
