"""The stage of a job (job 40, issue #15): every job the REST API and the MCP tools return carries `stage`, one of
implement, ci, qa, merge, release, done; failed and cancelled jobs keep the step where they stopped, retry starts again
at implement, and jobs stored before stages existed get one when the database is upgraded.

The server moves a job past running only while it drives it on GitHub, which it cannot reach here, so such moves are
written straight into the server's SQLite file. The upgrade is checked on a second server started on a database made
to look like one from before stages (schema version 13, no stage column). Everything checked goes over HTTP or MCP.
"""

import json
import sqlite3
import subprocess
import time
from contextlib import closing, contextmanager
from pathlib import Path

import httpx
import pytest

from lib.client import client as make_client
from lib.data import unique
from lib.server import stop, wait_ready

STAGES = {"implement", "ci", "qa", "merge", "release", "done"}


@pytest.fixture(scope="module")
def db_path(running_project):
    return running_project.env["MAO_JOBS_DB_PATH"]


def _db(path, sql, args=()):
    with closing(sqlite3.connect(path, timeout=10)) as conn:
        with conn:
            return conn.execute(sql, args).lastrowid


def mcp(http, name, arguments):
    r = http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


@pytest.fixture
def lab(client, db_path):
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text

    def job():
        r = client.post("/jobs", json={"project_id": project, "title": "T", "request": "R", "criteria": ["c"]})
        assert r.status_code == 201, r.text
        return r.json()

    def put(job_id, state, stage, detail=""):
        """Where the engine would have put it."""
        _db(db_path, "UPDATE jobs SET state = ?, detail = ?, stage = ? WHERE id = ?", (state, detail, stage, job_id))

    def get(job_id):
        r = client.get(f"/jobs/{job_id}")
        assert r.status_code == 200, r.text
        return r.json()

    return {"project": project, "job": job, "put": put, "get": get}


# --- every job the API returns has it


def test_every_way_a_job_comes_back_carries_its_stage(client, lab):
    job = lab["job"]()
    assert job["stage"] == "implement"
    job_id = job["id"]
    assert lab["get"](job_id)["stage"] == "implement"
    items = client.get("/jobs", params={"project_id": lab["project"]}).json()["contents"]
    assert [j["stage"] for j in items if j["id"] == job_id] == ["implement"]
    assert mcp(client, "get_job", {"job_id": job_id})["stage"] == "implement"
    found = mcp(client, "search_jobs", {"project_id": lab["project"]})["contents"]
    assert [j["stage"] for j in found if j["id"] == job_id] == ["implement"]
    registered = mcp(client, "register_job", {"project_id": lab["project"], "title": "T", "request": "R",
                                              "criteria": ["c"]})
    assert registered["stage"] == "implement"


def test_a_stage_cannot_be_given_by_a_caller(client, lab):
    r = client.post("/jobs", json={"project_id": lab["project"], "title": "T", "request": "R", "criteria": ["c"],
                                   "stage": "done"})
    assert r.status_code == 400, r.text
    job_id = lab["job"]()["id"]
    r = client.patch(f"/jobs/{job_id}", json={"request": "R2", "stage": "done"})
    assert r.status_code == 400, r.text
    assert lab["get"](job_id)["stage"] == "implement"


# --- cancel keeps the step where it stopped, retry starts again at implement


@pytest.mark.parametrize("stage", ["implement", "ci", "qa", "merge"])
@pytest.mark.parametrize("over", ["rest", "mcp"])
def test_cancel_keeps_the_stage_and_retry_goes_back_to_implement(client, lab, stage, over):
    job_id = lab["job"]()["id"]
    lab["put"](job_id, "checking" if stage != "implement" else "running", stage, "waiting")
    if over == "rest":
        cancelled = client.post(f"/jobs/{job_id}/cancel", json={"reason": "stop"}).json()
    else:
        cancelled = mcp(client, "cancel_job", {"job_id": job_id, "reason": "stop"})
    assert (cancelled["state"], cancelled["detail"], cancelled["stage"]) == ("cancelled", "stop", stage)
    assert lab["get"](job_id)["stage"] == stage
    if over == "rest":
        retried = client.post(f"/jobs/{job_id}/retry").json()
    else:
        retried = mcp(client, "retry_job", {"job_id": job_id})
    assert (retried["state"], retried["stage"]) == ("queued", "implement")


@pytest.mark.parametrize("stage", ["implement", "ci", "qa", "merge"])
def test_a_failed_job_keeps_the_stage_when_cancelled_and_restarts_at_implement(client, lab, stage):
    job_id = lab["job"]()["id"]
    lab["put"](job_id, "failed", stage, "not ready in time")
    r = client.post(f"/jobs/{job_id}/cancel")
    assert r.status_code == 200 and r.json()["stage"] == stage, r.text
    r = client.post(f"/jobs/{job_id}/retry")
    assert r.status_code == 200 and r.json()["stage"] == "implement", r.text


def test_actions_that_do_not_move_a_job_leave_its_stage(client, lab):
    job_id = lab["job"]()["id"]
    lab["put"](job_id, "checking", "qa", "QA is running")
    assert client.patch(f"/jobs/{job_id}", json={"request": "R2"}).json()["stage"] == "qa"
    assert client.post(f"/jobs/{job_id}/resumed").json()["stage"] == "qa"
    r = client.post(f"/jobs/{job_id}/qa-check/retry")
    assert r.status_code == 409, r.text  # no errored qa.yml check: nothing changes
    job = lab["get"](job_id)
    assert (job["state"], job["detail"], job["stage"]) == ("checking", "QA is running", "qa")


def test_the_state_filter_and_the_list_still_work_with_stages(client, lab):
    a, b = lab["job"]()["id"], lab["job"]()["id"]
    lab["put"](b, "staged", "release")
    r = client.get("/jobs", params={"project_id": lab["project"], "state": "staged"})
    assert r.status_code == 200, r.text
    assert [(j["id"], j["stage"]) for j in r.json()["contents"]] == [(b, "release")]
    r = client.get("/jobs", params={"project_id": lab["project"], "state": "queued"})
    assert [(j["id"], j["stage"]) for j in r.json()["contents"]] == [(a, "implement")]


# --- the upgrade of a database from before stages


_ports = iter(range(137, 200))


@contextmanager
def _second_server(running_project, db: Path):
    """Another server on `db`, on a port of its own. The shell that runs it ends before the server does, so stopping
    waits until the server no longer answers: only then is the database file free to be changed."""
    port = running_project.project.port + next(_ports)
    env = running_project.env | {"MAO_PORT": str(port), "MAO_JOBS_DB_PATH": str(db)}
    log = db.with_suffix(".log")
    with log.open("wb") as out:
        process = subprocess.Popen(running_project.project.run, shell=True, cwd=running_project.source, env=env,
                                   stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        wait_ready(f"http://127.0.0.1:{port}/health", process, 60, log)
        with make_client(f"http://127.0.0.1:{port}", running_project.project.auth_headers) as http:
            yield http
    finally:
        stop(process)
        _gone(f"http://127.0.0.1:{port}/health")


def _gone(url: str, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            httpx.get(url, timeout=1, trust_env=False)
        except httpx.HTTPError:
            return
        time.sleep(0.2)
    raise AssertionError(f"{url} still answers {timeout} s after the server was stopped")


class _Old:
    """A database as a server from before stages left it, filled with jobs at every point of the flow."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.expected: dict[int, str] = {}
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("ALTER TABLE jobs DROP COLUMN stage")
            conn.execute("ALTER TABLE jobs DROP COLUMN summary")  # added by version 14
            # events as it was before version 16 (job 57), and no issue_revisions yet
            conn.execute("DROP TABLE events")
            conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, "
                         "job_id INTEGER, type TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', actor TEXT, "
                         "at TEXT NOT NULL)")
            conn.execute("DROP TABLE issue_revisions")
            conn.execute("PRAGMA user_version = 13")
            conn.commit()

    def job(self, expected, state, detail="", qa=1, light=0):
        """A job in a project of its own: a project has at most one running or checking job."""
        project = unique("old")
        _db(self.path, "INSERT INTO projects (id, name, repo, routine_id, staging_branch, main_branch, checks, "
                       "created_at, qa) VALUES (?, 'P', ?, 'trig_1', 'staging', 'main', '[\"test\"]', "
                       "'2026-01-01T00:00:00Z', ?)", (project, f"me/{project}", qa))
        job_id = _db(self.path, "INSERT INTO jobs (project_id, title, request, criteria, depends, state, detail, light, "
                                "created_at, updated_at) VALUES (?, 'T', 'R', '[\"c\"]', '[]', ?, ?, ?, "
                                "'2026-01-01T00:00:00Z', '2026-01-02T00:00:00Z')", (project, state, detail, light))
        self.expected[job_id] = expected
        return job_id

    def run(self, job_id, kind="implement", pr=None, sha=None):
        return _db(self.path, "INSERT INTO runs (job_id, kind, key, branch, pr, head_sha, started_at) "
                              "VALUES (?, ?, 'k', 'b', ?, ?, '2026-01-01T00:00:00Z')", (job_id, kind, pr, sha))

    def check(self, run_id, sha, passed):
        _db(self.path, "INSERT INTO qa_checks (run_id, sha, ref, started_at, passed) "
                       "VALUES (?, ?, 'main', '2026-01-01T00:00:00Z', ?)", (run_id, sha, passed))

    def event(self, job_id, type_):
        _db(self.path, "INSERT INTO events (project_id, job_id, type, detail, actor, at) SELECT project_id, id, ?, "
                       "'', NULL, '2026-01-01T00:00:00Z' FROM jobs WHERE id = ?", (type_, job_id))


@pytest.fixture(scope="module")
def old_db(running_project, tmp_path_factory):
    """A fresh database the server under test made, then taken back to before stages."""
    path = tmp_path_factory.mktemp("old") / "jobs.db"
    with _second_server(running_project, path):
        pass
    return _Old(path)


def _upgraded(running_project, old):
    with _second_server(running_project, old.path) as http:
        return {j["id"]: j for j in http.get("/jobs", params={"size": 100}).json()["contents"]}


def test_stored_jobs_get_a_stage_from_their_state_and_runs(running_project, old_db):
    o = old_db
    o.run(o.job("implement", "queued"))
    o.run(o.job("implement", "running"), pr=None)
    o.run(o.job("release", "staged"), pr=1, sha="a")
    o.run(o.job("done", "released"), pr=2, sha="a")
    # checking: the latest implement run decides
    j = o.job("ci", "checking", "test: pending"); o.run(j, pr=3, sha="a")
    j = o.job("merge", "checking", "needs a person to merge: changes .github/x"); o.run(j, pr=4, sha="a")
    j = o.job("qa", "checking", "QA session"); o.run(j, pr=5, sha="a"); o.run(j, "qa", pr=5, sha="a")
    j = o.job("merge", "checking", "GitHub refused the merge (409)"); r = o.run(j, pr=6, sha="a")
    o.check(o.run(j, "qa", pr=6, sha="a"), "a", 1)
    j = o.job("qa", "checking", "QA failed"); o.run(j, pr=7, sha="a"); o.check(o.run(j, "qa", pr=7, sha="a"), "a", 0)
    # a QA run of an earlier implement run does not count
    j = o.job("ci", "checking", "test: pending"); o.run(j, pr=8, sha="a"); o.run(j, "qa", pr=8, sha="a")
    o.run(j, pr=9, sha="b")
    # no QA for projects with qa = false or light jobs
    j = o.job("ci", "checking", "test: pending", qa=0); o.run(j, pr=10, sha="a")
    o.run(j, "qa", pr=10, sha="a")
    j = o.job("ci", "failed", "not ready in time: test: failure", light=1); o.run(j, pr=11, sha="a")
    o.run(j, "qa", pr=11, sha="a")
    # failed and cancelled: where they stopped
    o.job("implement", "failed", "could not start")  # no run at all
    o.run(o.job("implement", "failed", "no pull request in time"))
    j = o.job("qa", "cancelled", ""); o.run(j, pr=12, sha="a"); o.run(j, "qa", pr=12, sha="a")
    j = o.job("ci", "failed", "the pull request was closed"); o.run(j, pr=13, sha="a")

    jobs = _upgraded(running_project, o)
    assert {i: jobs[i]["stage"] for i in o.expected} == o.expected
    assert all(j["stage"] in STAGES for j in jobs.values())
    # the upgrade moves nothing: state, detail and updated_at as stored, and no event recorded
    with closing(sqlite3.connect(o.path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
        assert {r[0] for r in conn.execute("SELECT updated_at FROM jobs")} == {"2026-01-02T00:00:00Z"}


def test_a_job_cancelled_in_the_queue_after_a_retry_stopped_at_implement(running_project, tmp_path):
    """Retried after its pull request failed, then cancelled before a new session started: the old run still has a
    pull request, but the job stopped in the queue. The server live gives such a job `implement` (retry -> implement,
    cancel keeps it), and the stored events say so; the upgrade calls it `ci`, a step it never reached again."""
    path = tmp_path / "jobs.db"
    with _second_server(running_project, path):
        pass
    o = _Old(path)
    j = o.job("implement", "cancelled", "not needed")
    o.run(j, pr=1, sha="a")
    for t in ("running", "checking", "failed", "queued", "cancelled"):
        o.event(j, t)
    jobs = _upgraded(running_project, o)
    assert jobs[j]["stage"] == "implement", (
        f"a job cancelled while queued after a retry got stage {jobs[j]['stage']!r} on upgrade, not 'implement'")


def test_the_same_history_made_live_reports_implement(client, lab, db_path):
    """The live counterpart of the test above: what the upgrade should agree with."""
    job_id = lab["job"]()["id"]
    lab["put"](job_id, "failed", "ci", "the pull request was closed")
    assert client.post(f"/jobs/{job_id}/retry").json()["stage"] == "implement"
    assert client.post(f"/jobs/{job_id}/cancel").json()["stage"] == "implement"
