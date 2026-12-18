"""The implement session disputes a failing QA test (job 61, issue #25 first part): when the latest qa.yml check of the
head failed and a `MAO-QA-DISPUTE <head>` comment exists, the engine stops the job for a person with detail
`needs a person to merge: the implement session says a QA test is wrong` and stage qa.

The engine reaches that only while it drives a job on GitHub, which it cannot reach here, so the runs, the failed
check and the stop are written straight into the server's SQLite file, as the engine leaves them. Everything checked
goes over HTTP or the MCP endpoint: how a person sees and handles such a job, and that the request added no way to
re-run QA on the same commit (that is the second part of issue #25).
"""

import json
import sqlite3
from contextlib import closing

import pytest

from lib.data import unique

SHA = "a" * 40
DISPUTED = "needs a person to merge: the implement session says a QA test is wrong"
T1 = "projects/mao-server/test_x.py::test_one"


@pytest.fixture(scope="module")
def db_path(running_project):
    return running_project.env["MAO_JOBS_DB_PATH"]


def _db(path, sql, args=()):
    with closing(sqlite3.connect(path, timeout=10)) as conn:
        with conn:
            return conn.execute(sql, args).lastrowid


def mcp(client, name, arguments):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


@pytest.fixture
def disputed(client, db_path):
    """A job linked to an issue whose QA failed on its head and that the engine stopped for the dispute."""
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text
    r = client.post("/issues", json={"project_ids": [project], "title": "I", "body": "B"})
    assert r.status_code == 201, r.text
    issue = r.json()["id"]
    r = client.post("/jobs", json={"project_id": project, "title": "T", "request": "R", "criteria": ["c"],
                                   "issue_id": issue})
    assert r.status_code == 201, r.text
    job_id = r.json()["id"]

    def run(kind):
        return _db(db_path, "INSERT INTO runs (job_id, kind, key, pr, started_at, head_sha)"
                            " VALUES (?, ?, 'k', 1, '2026-12-01T00:00:00Z', ?)", (job_id, kind, SHA))

    run("implement")
    session = run("qa")
    result = {"project": project, "sha": SHA, "passed": False,
              "counts": {"passed": 1, "failed": 1, "errors": 0, "skipped": 0},
              "failures": [{"test": T1, "message": "m"}], "setup_error": None}
    _db(db_path, "INSERT INTO qa_checks (run_id, sha, ref, started_at, dispatched_at, url, passed, result)"
                 " VALUES (?, ?, 'qa/job-x', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z', 'https://x/runs/1', 0, ?)",
        (session, SHA, json.dumps(result)))
    for detail, stage in (("the QA tests failed: waiting for a fix", "qa"), (DISPUTED, "qa")):  # as set_state does
        _db(db_path, "UPDATE jobs SET state = 'checking', detail = ?, stage = ? WHERE id = ?", (detail, stage, job_id))
        _db(db_path, "INSERT INTO events (item_type, item_id, action, detail, actor, at)"
                     " VALUES ('job', ?, 'checking', ?, 'system', '2026-12-01T01:00:00Z')", (str(job_id), detail))
    return {"project": project, "issue": issue, "job": job_id}


def _job(client, job_id):
    r = client.get(f"/jobs/{job_id}")
    assert r.status_code == 200, r.text
    return r.json()


def _result(client, d):
    r = client.get(f"/projects/{d['project']}/results")
    assert r.status_code == 200, r.text
    return next(row for row in r.json() if row["id"] == d["job"])


def test_a_disputed_job_reads_as_needing_a_person_at_qa_everywhere(client, disputed):
    job = _job(client, disputed["job"])
    assert (job["state"], job["detail"], job["stage"]) == ("checking", DISPUTED, "qa")
    listed = client.get("/jobs", params={"project_id": disputed["project"], "state": "checking"}).json()["contents"]
    assert [(j["id"], j["stage"], j["detail"]) for j in listed] == [(disputed["job"], "qa", DISPUTED)]
    out = mcp(client, "get_job", {"job_id": disputed["job"]})
    assert not out.get("isError"), out
    got = json.loads(out["content"][0]["text"])
    assert (got["detail"], got["stage"]) == (DISPUTED, "qa")
    # the stop is a "needs a person" stop like the others: in the issue's events and the results
    events = client.get(f"/issues/{disputed['issue']}").json()["events"]
    assert DISPUTED in [e["detail"] for e in events]
    row = _result(client, disputed)
    assert row["handed_to_person"] == 1
    assert not any(row["interventions"].values()), "a dispute is no intervention"


def test_qa_is_not_re_run_on_the_disputed_commit(client, disputed):
    """No way to re-run QA on the same commit was added: the errored-check re-run still refuses a failed check."""
    r = client.post(f"/jobs/{disputed['job']}/qa-check/retry", json={"reason": "the test was fixed"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "WRONG_STATE", r.text
    out = mcp(client, "retry_qa_check", {"job_id": disputed["job"]})
    assert out.get("isError"), out
    job = _job(client, disputed["job"])
    assert (job["state"], job["detail"], job["stage"]) == ("checking", DISPUTED, "qa")
    assert _result(client, disputed)["interventions"]["qa_retried"] == 0


def test_a_person_cancels_a_disputed_job_then_retries_it(client, disputed):
    r = client.post(f"/jobs/{disputed['job']}/retry")
    assert r.status_code == 409, "a checking job is not retried as a whole"
    r = client.post(f"/jobs/{disputed['job']}/cancel", json={"reason": "the QA test was right"})
    assert r.status_code == 200, r.text
    assert (r.json()["state"], r.json()["stage"]) == ("cancelled", "qa"), "it stopped at qa"
    assert _result(client, disputed)["interventions"]["cancelled"] == 1
    r = client.post(f"/jobs/{disputed['job']}/retry")
    assert r.status_code == 200, r.text
    assert (r.json()["state"], r.json()["stage"]) == ("queued", "implement")


def test_a_disputed_job_is_not_read_without_a_token(anonymous_client, disputed):
    assert anonymous_client.get(f"/jobs/{disputed['job']}").status_code == 401
    assert anonymous_client.post(f"/jobs/{disputed['job']}/cancel").status_code == 401
