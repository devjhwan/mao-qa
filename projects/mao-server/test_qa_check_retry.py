"""A person re-runs a qa.yml check that ended in an error (job 19, issue #13): retry_qa_check,
POST /jobs/{id}/qa-check/retry.

There is no HTTP way to make a QA session or a qa.yml check: the server makes them while it drives a job on GitHub,
which it cannot reach here. So the runs, checks and the stopped job are written straight into the server's SQLite
file (as the flow engine would leave them); everything checked goes over HTTP or the MCP endpoint.
"""

import json
import sqlite3
from contextlib import closing

import pytest

from lib.client import client as make_client, send_concurrently
from lib.data import unique

SHA, SHA2 = "a" * 40, "b" * 40
ERROR = "could not start qa.yml: Client error '403 Forbidden' for url 'https://api.github.com/repos/me/qa/actions'"
NEEDS_PERSON = "needs a person to merge"
T1 = "projects/mao-server/test_x.py::test_one"


@pytest.fixture(scope="module")
def db_path(running_project):
    return running_project.env["MAO_JOBS_DB_PATH"]


def _db(db_path, sql, args=()):
    with closing(sqlite3.connect(db_path, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        with conn:
            cur = conn.execute(sql, args)
            return cur.lastrowid if sql.lstrip().upper().startswith(("INSERT", "UPDATE")) else [dict(r) for r in cur]


def qa_result(failures):
    return {"project": "p", "sha": SHA, "passed": not failures,
            "counts": {"passed": 1, "failed": len(failures), "errors": 0, "skipped": 0},
            "failures": [{"test": t, "message": "m"} for t in failures], "setup_error": None}


@pytest.fixture
def lab(client, db_path):
    """A job stopped by a qa.yml check that could not start (the state job #17 was left in)."""
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text
    job = client.post("/jobs", json={"project_id": project, "title": "T", "request": "R", "criteria": ["c"]})
    assert job.status_code == 201, job.text
    job_id = job.json()["id"]

    def run(kind, sha=SHA):
        return _db(db_path, "INSERT INTO runs (job_id, kind, key, started_at, head_sha)"
                            " VALUES (?, ?, 'k', '2026-12-01T00:00:00Z', ?)", (job_id, kind, sha))

    def check(run_id, sha=SHA, error=None, result=None, ref="qa/job-x"):
        return _db(db_path, "INSERT INTO qa_checks (run_id, sha, ref, started_at, dispatched_at, passed, result, error)"
                            " VALUES (?, ?, ?, '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z', ?, ?, ?)",
                   (run_id, sha, ref, None if result is None else int(result["passed"]),
                    None if result is None else json.dumps(result), error))

    def state(state, detail):
        _db(db_path, "UPDATE jobs SET state = ?, detail = ? WHERE id = ?", (state, detail, job_id))

    def checks():
        return _db(db_path, "SELECT q.* FROM qa_checks q JOIN runs r ON q.run_id = r.id WHERE r.job_id = ?"
                            " ORDER BY q.id", (job_id,))

    def events(type_="qa_retried"):
        r = client.get(f"/jobs/{job_id}")
        assert r.status_code == 200, r.text
        return [e for e in r.json()["events"] if e["action"] == type_]

    def results():
        r = client.get(f"/projects/{project}/results")
        assert r.status_code == 200, r.text
        return next(row for row in r.json() if row["id"] == job_id)

    implement = run("implement")
    session = run("qa")
    errored = check(session, error=ERROR)
    state("checking", f"{NEEDS_PERSON}: {ERROR}")
    return {"db": db_path, "project": project, "job": job_id, "implement": implement, "session": session, "errored": errored,
            "run": run, "check": check, "state": state, "checks": checks, "events": events, "results": results}


def retry(client, job_id, body=None):
    return client.post(f"/jobs/{job_id}/qa-check/retry", **({} if body is None else {"json": body}))


def mcp(client, name, arguments):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def wrong_state(r):
    assert r.status_code != 500, r.text
    return r.status_code == 409 and r.json()["error"]["code"] == "WRONG_STATE"


# --- accepted


def test_retry_over_http_then_mcp_keeps_history_and_counts_each(client, lab):
    before = lab["checks"]()
    r = retry(client, lab["job"], {"reason": "gave the token Actions write"})
    assert r.status_code == 200, r.text
    assert (r.json()["id"], r.json()["state"]) == (lab["job"], "checking")
    errored, new = lab["checks"]()
    assert errored == before[0], "the errored check stays as it was"
    assert (new["run_id"], new["sha"], new["ref"]) == (lab["session"], SHA, "qa/job-x")
    assert (new["dispatched_at"], new["url"], new["passed"], new["result"], new["error"]) == (None,) * 5

    # the re-run ends in an error again (as the engine would leave it) and is retried with the MCP tool
    _db(lab["db"], "UPDATE qa_checks SET dispatched_at = '2026-12-02T00:00:00Z', error = ? WHERE id = ?",
        (ERROR, new["id"]))
    out = mcp(client, "retry_qa_check", {"job_id": lab["job"]})
    assert not out.get("isError"), out
    assert len(lab["checks"]()) == 3
    assert [e["detail"] for e in lab["events"]()] == ["gave the token Actions write", ""]
    row = lab["results"]()
    assert row["interventions"]["qa_retried"] == 2 and row["interventions"]["retried"] == 0
    assert row["alone"] is False


def test_concurrent_retries_make_one_new_check_and_one_event(client, server, project, lab):
    answers = send_concurrently(server, [("POST", f"/jobs/{lab['job']}/qa-check/retry")] * 6,
                                headers=dict(project.auth_headers))
    codes = sorted(r.status_code for r in answers)
    assert codes == [200] + [409] * 5, [r.text for r in answers]
    assert len(lab["checks"]()) == 2
    assert len(lab["events"]()) == 1
    assert lab["results"]()["interventions"]["qa_retried"] == 1


# --- refused, and nothing stored


def _unchanged(client, lab, r):
    assert wrong_state(r), r.text
    assert len(lab["checks"]()) == 1 and lab["events"]() == []
    assert lab["results"]()["interventions"]["qa_retried"] == 0


@pytest.mark.parametrize("state, detail", [
    ("failed", f"{NEEDS_PERSON}: {ERROR}"),                    # not checking
    ("cancelled", ""),
    ("staged", ""),
    ("queued", ""),
    ("checking", f"{NEEDS_PERSON}: changes .github/workflows/ci.yml"),  # stopped for something else
    ("checking", f"{NEEDS_PERSON}: the QA session did not say it was done"),
])
def test_an_errored_check_is_not_re_run_unless_it_is_what_stops_the_job(client, lab, state, detail):
    lab["state"](state, detail)
    _unchanged(client, lab, retry(client, lab["job"]))


def test_an_errored_check_of_an_older_qa_session_is_not_re_run(client, lab):
    lab["run"]("qa")  # the head changed and a new QA session started; it has no check yet
    _unchanged(client, lab, retry(client, lab["job"]))


def test_an_errored_check_of_an_earlier_attempt_is_not_re_run(client, lab):
    lab["run"]("implement")  # the job was retried as a whole: a new implement run, no QA session yet
    _unchanged(client, lab, retry(client, lab["job"]))


def test_an_errored_check_followed_by_a_failed_one_on_the_head_is_not_re_run(client, lab):
    lab["check"](lab["session"], result=qa_result([T1]))
    r = retry(client, lab["job"])
    assert wrong_state(r), r.text
    assert len(lab["checks"]()) == 2 and lab["events"]() == []


def test_retry_job_still_refuses_a_job_stopped_by_an_errored_check(client, lab):
    r = client.post(f"/jobs/{lab['job']}/retry", json={"reason": "x"})
    assert wrong_state(r), r.text
    _unchanged(client, lab, r)
    lab["state"]("failed", "not ready in time")
    assert client.post(f"/jobs/{lab['job']}/retry").status_code == 200, "retry_job works as before"
    assert lab["events"]() == [] and len(lab["checks"]()) == 1


# --- wrong input, permissions


@pytest.mark.parametrize("body", [
    {"reason": "x" * 201}, {"reason": "two\nlines"}, {"reason": 5}, {"reason": ""}, {"reason": "ok", "extra": 1},
    ["reason"],
])
def test_a_bad_reason_is_refused_and_stores_nothing(client, lab, body):
    r = retry(client, lab["job"], body)
    assert r.status_code == 400, r.text
    _unchanged_any(lab)


def _unchanged_any(lab):
    assert len(lab["checks"]()) == 1 and lab["events"]() == []


def test_a_read_token_and_no_token_cannot_re_run(client, anonymous_client, server, lab):
    r = client.post("/auth/tokens", json={"name": unique("reader"), "scope": "read"})
    assert r.status_code == 201, r.text
    with make_client(server, {"Authorization": f"Bearer {r.json()['token']}"}) as reader:
        assert reader.post(f"/jobs/{lab['job']}/qa-check/retry").status_code == 403
        assert reader.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "retry_qa_check", "arguments": {"job_id": lab["job"]}}}).status_code == 403
    assert anonymous_client.post(f"/jobs/{lab['job']}/qa-check/retry").status_code == 401
    _unchanged_any(lab)


@pytest.mark.parametrize("job_id", [999_999_999, 0, -1, 2**63, 2**64, -(2**63) - 1])
def test_a_missing_or_impossible_job_is_404(client, job_id):
    r = retry(client, job_id)
    assert r.status_code == 404, r.text
    out = mcp(client, "retry_qa_check", {"job_id": job_id})
    assert out.get("isError") and "not found" in out["content"][0]["text"].lower(), out


# --- with job 18: the first check of a run is the first with a result


def test_the_re_run_is_the_check_a_verdict_note_classifies(client, lab):
    assert retry(client, lab["job"]).status_code == 200
    rerun = lab["checks"]()[-1]["id"]
    _db(lab["db"], "UPDATE qa_checks SET dispatched_at = '2026-12-02T00:00:00Z', passed = 0, result = ? WHERE id = ?",
        (json.dumps(qa_result([T1])), rerun))
    lab["check"](lab["session"], sha=SHA2, result=qa_result(["projects/mao-server/test_x.py::test_later"]))
    attack, = lab["results"]()["attacks"]
    assert attack["verdict"] == "BROKEN" and attack["found"] == [{"test": T1, "class": None}]
    r = client.post(f"/jobs/{lab['job']}/notes", json={"kind": "verdict", "label": "real", "text": "t",
                                                       "run_id": lab["session"], "test": T1})
    assert r.status_code == 201, r.text
    r = client.post(f"/jobs/{lab['job']}/notes", json={"kind": "verdict", "label": "real", "text": "t",
                                                       "run_id": lab["session"],
                                                       "test": "projects/mao-server/test_x.py::test_later"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "TEST_NOT_FAILED", r.text
    assert lab["results"]()["attacks"][0]["counts"]["real"] == 1
