"""Refused session starts are retried (job 27, issue #20).

The project instance of conftest.py has no routine token, so it never starts a session. These tests start two more
instances of the same checkout (its virtual environment, no reinstall) with a routine token:

- `routine`: https://api.anthropic.com is answered by lib.fake_https, so each test decides what the routine API says
  (429 with or without Retry-After, other refusals, 5xx, a session URL) and when.
- `unreachable`: the routine API cannot be connected to at all.

Both tick every second and have MAO_JOB_TIMEOUT_HOURS=2. Everything checked goes over HTTP.
"""

import json
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import pytest

from lib.client import client as make_client
from lib.data import unique
from lib.fake_https import Answer, FakeHttps
from lib.server import stop, wait_ready

API = "api.anthropic.com"
ADMIN = "qa-mao-server-retry-admin-token-0123456789"
TIMEOUT_HOURS = 2
SESSION = "https://claude.ai/code/session_qa"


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
def fake(tmp_path_factory):
    api = FakeHttps(tmp_path_factory.mktemp("fake-api"), [API])
    yield api
    api.close()


@pytest.fixture(scope="module")
def routine(running_project, fake, tmp_path_factory):
    with _instance(running_project, tmp_path_factory.mktemp("routine"),
                   {"HTTPS_PROXY": fake.proxy_url, "HTTP_PROXY": fake.proxy_url,
                    "SSL_CERT_FILE": str(fake.ca_file)}) as instance:
        yield instance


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
    """A new project with its own routine id on an instance; the fake API answers by the routine id in the path."""

    def __init__(self, instance, fake, answers):
        self.http, self.fake = instance["client"], fake
        self.routine_id = "trig_" + unique("r").replace("-", "").replace("_", "")
        self.project = unique("qa")
        self.answers = list(answers)
        r = self.http.post("/projects", json={"id": self.project, "name": "QA", "repo": f"me/{self.project}",
                                              "routine_id": self.routine_id})
        assert r.status_code == 201, r.text

    def requests(self):
        return [r for r in self.fake.requests if f"/routines/{self.routine_id}/" in r.path] if self.fake else []

    def add_job(self, title="T"):
        r = self.http.post("/jobs", json={"project_id": self.project, "title": title, "request": "R",
                                          "criteria": ["c"]})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def job(self, job_id):
        r = self.http.get(f"/jobs/{job_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def result(self, job_id):
        r = self.http.get(f"/projects/{self.project}/results")
        assert r.status_code == 200, r.text
        return next(row for row in r.json() if row["id"] == job_id)

    def wait_job(self, job_id, check, timeout=15, what="the job"):
        return wait_until(lambda: (lambda j: j if check(j) else None)(self.job(job_id)), timeout, what)

    def cancel_all(self):
        for job in self.http.get("/jobs", params={"project_id": self.project}).json()["contents"]:
            if job["state"] in ("queued", "running", "checking"):
                self.http.post(f"/jobs/{job['id']}/cancel")


@pytest.fixture
def lab(routine, fake):
    lock = threading.Lock()
    labs = []

    def make(*queued):
        made = Lab(routine, fake, queued)
        labs.append(made)
        return made

    def answer(request):
        with lock:
            for made in labs:
                if f"/routines/{made.routine_id}/" in request.path and made.answers:
                    return made.answers.pop(0)
        return Answer(403, "no answer queued by the test")

    fake.answer = answer
    yield make
    for made in labs:
        made.cancel_all()


def too_many(retry_after=None, text="slow down"):
    return Answer(429, text, {"Retry-After": retry_after} if retry_after is not None else {})


def started():
    return Answer(200, json.dumps({"claude_code_session_url": SESSION}))


def is_waiting(job):
    return job["state"] == "queued" and job["start_refused_at"] is not None


def types(job):
    return [e["type"] for e in job["events"]]


# --- a 429 waits, and the attempt leaves nothing behind


def test_429_leaves_the_job_queued_with_the_reason_and_no_trace_of_a_start(lab):
    lab = lab(too_many(text="rate limited"))
    job_id = lab.add_job()
    job = lab.wait_job(job_id, is_waiting, what="the refused start")
    assert job["detail"] == "routine API answered 429: rate limited"
    assert _ts(job["start_retry_at"]) - _ts(job["start_refused_at"]) == timedelta(minutes=10)
    assert abs(_ts(job["start_refused_at"]) - datetime.now(timezone.utc)) < timedelta(minutes=1)
    assert job["runs"] == [] and types(job) == ["queued"], "a refused attempt must not look started"
    time.sleep(3)  # three ticks: nothing is sent before the retry is due
    assert len(lab.requests()) == 1
    row = lab.result(job_id)
    assert row["automatic"] == {"start_retried": 0, "resumed": 0}
    assert not any(row["interventions"].values()) and row["minutes"]["waiting"] is None


@pytest.mark.parametrize("form", ["seconds", "http-date"])
def test_retry_after_says_when_to_try_again(lab, form):
    at = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(microsecond=0)
    header = "3600" if form == "seconds" else format_datetime(at, usegmt=True)
    lab = lab(too_many(header))
    job = lab.wait_job(lab.add_job(), is_waiting)
    retry_at = _ts(job["start_retry_at"])
    if form == "seconds":
        assert retry_at - _ts(job["start_refused_at"]) == timedelta(hours=1)
    else:
        assert retry_at == at
    assert job["runs"] == [] and types(job) == ["queued"]


def test_unreadable_retry_after_falls_back_to_ten_minutes(lab):
    lab = lab(too_many("soon"))
    job = lab.wait_job(lab.add_job(), is_waiting)
    assert _ts(job["start_retry_at"]) - _ts(job["start_refused_at"]) == timedelta(minutes=10)


def test_an_unreachable_routine_api_is_retried_too(unreachable):
    lab = Lab(unreachable, None, [])
    try:
        job = lab.wait_job(lab.add_job(), is_waiting, what="the refused start")
        assert job["detail"].startswith("could not reach the routine API"), job["detail"]
        assert _ts(job["start_retry_at"]) - _ts(job["start_refused_at"]) == timedelta(minutes=10)
        assert job["runs"] == [] and types(job) == ["queued"]
    finally:
        lab.cancel_all()


# --- a waiting job and the next one


def test_a_waiting_job_holds_back_the_next_job_of_its_project_until_cancelled(lab):
    lab = lab(too_many(), started())
    first = lab.add_job("first")
    lab.wait_job(first, is_waiting)
    second = lab.add_job("second")
    time.sleep(3)
    assert lab.job(second)["state"] == "queued" and len(lab.requests()) == 1
    assert lab.http.post(f"/jobs/{first}/cancel").status_code == 200
    lab.wait_job(second, lambda j: j["state"] == "running", what="the next job to start")
    assert lab.job(first)["state"] == "cancelled" and len(lab.requests()) == 2


# --- cancelled while the refused attempt is on its way


def test_cancelled_while_the_refused_attempt_is_on_its_way(lab):
    hold = threading.Event()
    answer = too_many()
    answer.hold = hold
    lab = lab(answer)
    job_id = lab.add_job()
    wait_until(lab.requests, what="the start request")
    assert lab.job(job_id)["state"] == "running"
    assert lab.http.post(f"/jobs/{job_id}/cancel").status_code == 200
    hold.set()
    time.sleep(3)
    job = lab.job(job_id)
    assert (job["state"], job["start_refused_at"], job["start_retry_at"]) == ("cancelled", None, None)
    assert job["runs"] == [] and types(job) == ["queued", "cancelled"]
    assert len(lab.requests()) == 1


# --- refusals that are not retried, and answers that are not refusals


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 422, 301])
def test_other_refusals_fail_at_once(lab, status):
    lab = lab(Answer(status, "no", {"Location": "https://example.invalid/"} if status == 301 else {}))
    job_id = lab.add_job()
    job = lab.wait_job(job_id, lambda j: j["state"] == "failed", what="the failure")
    assert job["detail"] == f"routine API answered {status}: no"
    assert (job["start_refused_at"], job["start_retry_at"]) == (None, None)
    time.sleep(2)
    assert len(lab.requests()) == 1
    assert lab.result(job_id)["automatic"]["start_retried"] == 0


@pytest.mark.parametrize("answer, detail", [(Answer(503, "down", {"Retry-After": "60"}), "start not confirmed: "
                                             "routine API answered 503"),
                                            (Answer(200, "{}"), "start not confirmed: unexpected answer from the "
                                             "routine API")])
def test_unknown_starts_are_not_retried(lab, answer, detail):
    lab = lab(answer)
    job_id = lab.add_job()
    job = lab.wait_job(job_id, lambda j: j["state"] == "running" and j["detail"], what="the unconfirmed start")
    assert job["detail"] == detail
    assert (job["start_refused_at"], job["start_retry_at"]) == (None, None) and len(job["runs"]) == 1
    time.sleep(2)
    assert len(lab.requests()) == 1


# --- broken: found by this QA session


def test_a_429_with_an_absurd_retry_after_is_still_a_refusal_that_starts_nothing(lab):
    """A 429 whose Retry-After is too far to compute (here ~3 million years) raised OverflowError out of the start,
    so the job was left `running` with a run and a `running` event although no session was started: it then sits
    there until the job timeout. A refused start must not leave the job looking started (waiting, or at worst
    failed, are both acceptable)."""
    lab = lab(too_many("99999999999999"))
    job_id = lab.add_job()
    wait_until(lab.requests, what="the start request")
    time.sleep(3)
    job = lab.job(job_id)
    assert job["state"] in ("queued", "failed"), (job["state"], job["detail"])
    assert job["runs"] == [] or job["state"] == "failed"
    assert "running" not in types(job)
