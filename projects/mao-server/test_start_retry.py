"""Refused session starts are retried (job 27, issue #20).

The project instance of conftest.py has no routine token, so it never starts a session. These tests start another
instance of the same checkout (its virtual environment, no reinstall) with a routine token:

- `unreachable`: the routine API cannot be connected to at all.

It ticks every second and has MAO_JOB_TIMEOUT_HOURS=2. Everything checked goes over HTTP.
"""

import socket
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest

from lib.client import client as make_client
from lib.data import unique
from lib.server import stop, wait_ready

ADMIN = "qa-mao-server-retry-admin-token-0123456789"
TIMEOUT_HOURS = 2


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def _instance(running_project, workdir, overrides):
    """Another server from the same checkout and virtual environment, with its own port and database."""
    port = _free_port()
    workdir.mkdir(parents=True, exist_ok=True)
    env = dict(running_project.env) | {"MAO_PORT": str(port), "MAO_JOBS_DB_PATH": str(workdir / "jobs.db"),
                                       "MAO_ADMIN_TOKEN": ADMIN, "MAO_POLL_SECONDS": "1",
                                       "MAO_ROUTINE_TOKEN": "qa-routine-token",
                                       "MAO_JOB_TIMEOUT_HOURS": str(TIMEOUT_HOURS)} | overrides
    log = workdir / "server.log"
    with log.open("wb") as out:
        process = subprocess.Popen(running_project.project.run, shell=True, cwd=running_project.source, env=env,
                                   stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    try:
        wait_ready(base + "/health", process, 60, log)
        with make_client(base, {"Authorization": f"Bearer {ADMIN}"}) as http:
            yield {"client": http, "log": log}
    finally:
        stop(process)


@pytest.fixture(scope="module")
def unreachable(running_project, tmp_path_factory):
    closed = f"http://127.0.0.1:{_free_port()}"  # nothing listens here
    with _instance(running_project, tmp_path_factory.mktemp("unreachable"),
                   {"HTTPS_PROXY": closed, "HTTP_PROXY": closed}) as instance:
        yield instance


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def wait_until(check, timeout=15, what="the condition"):
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.1)


class Lab:
    """A new project with its own routine id on an instance."""

    def __init__(self, instance, fake, answers):
        self.http = instance["client"]
        self.routine_id = "trig_" + unique("r").replace("-", "").replace("_", "")
        self.project = unique("qa")
        r = self.http.post("/projects", json={"id": self.project, "name": "QA", "repo": f"me/{self.project}",
                                              "routine_id": self.routine_id})
        assert r.status_code == 201, r.text

    def add_job(self, title="T"):
        r = self.http.post("/jobs", json={"project_id": self.project, "title": title, "request": "R",
                                          "criteria": ["c"]})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def job(self, job_id):
        r = self.http.get(f"/jobs/{job_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def wait_job(self, job_id, check, timeout=15, what="the job"):
        return wait_until(lambda: (lambda j: j if check(j) else None)(self.job(job_id)), timeout, what)

    def cancel_all(self):
        for job in self.http.get("/jobs", params={"project_id": self.project}).json()["contents"]:
            if job["state"] in ("queued", "running", "checking"):
                self.http.post(f"/jobs/{job['id']}/cancel")


def is_waiting(job):
    return job["state"] == "queued" and job["start_refused_at"] is not None


def types(job):
    return [e["action"] for e in job["events"]]


def test_an_unreachable_routine_api_is_retried_too(unreachable):
    lab = Lab(unreachable, None, [])
    try:
        job = lab.wait_job(lab.add_job(), is_waiting, what="the refused start")
        assert job["detail"].startswith("could not reach the routine API"), job["detail"]
        assert _ts(job["start_retry_at"]) - _ts(job["start_refused_at"]) == timedelta(minutes=10)
        assert job["runs"] == [] and types(job) == ["queued"]
    finally:
        lab.cancel_all()
