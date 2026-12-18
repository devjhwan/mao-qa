"""Recording that a stopped session was told to continue (job 27, issue #20): POST /jobs/{id}/resumed and the MCP
tool record_resume, counted in job_results as automatic.resumed.

The server makes running and checking jobs only while it drives a job on GitHub, which it cannot reach here, so the
job's state is written straight into the server's SQLite file; everything checked goes over HTTP or MCP.
"""

import sqlite3
from contextlib import closing

import pytest

from lib.client import client as make_client, send_concurrently
from lib.data import unique


@pytest.fixture(scope="module")
def db_path(running_project):
    return running_project.env["MAO_JOBS_DB_PATH"]


def _db(db_path, sql, args=()):
    with closing(sqlite3.connect(db_path, timeout=10)) as conn:
        with conn:
            conn.execute(sql, args)


@pytest.fixture
def lab(client, db_path):
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text

    def job(state="running", detail=""):
        r = client.post("/jobs", json={"project_id": project, "title": "T", "request": "R", "criteria": ["c"]})
        assert r.status_code == 201, r.text
        job_id = r.json()["id"]
        _db(db_path, "UPDATE jobs SET state = ?, detail = ? WHERE id = ?", (state, detail, job_id))
        return job_id

    def get(job_id):
        r = client.get(f"/jobs/{job_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def result(job_id):
        r = client.get(f"/projects/{project}/results")
        assert r.status_code == 200, r.text
        return next(row for row in r.json() if row["id"] == job_id)

    return {"project": project, "job": job, "get": get, "result": result,
            "state": lambda job_id, s: _db(db_path, "UPDATE jobs SET state = ? WHERE id = ?", (s, job_id))}


def resumed(http, job_id, body=None):
    return http.post(f"/jobs/{job_id}/resumed", **({} if body is None else {"json": body}))


def mcp(http, name, arguments):
    r = http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def resumes(job):
    return [e["detail"] for e in job["events"] if e["action"] == "resumed"]


@pytest.mark.parametrize("state", ["running", "checking"])
def test_resumed_is_recorded_without_touching_the_job(client, lab, state):
    job_id = lab["job"](state, "a QA session is checking it")
    before = lab["get"](job_id)
    r = resumed(client, job_id, {"reason": "  usage limit lifted at 18:00  "})
    assert r.status_code == 200, r.text
    assert (r.json()["id"], r.json()["state"], r.json()["detail"]) == (job_id, state, "a QA session is checking it")
    out = mcp(client, "record_resume", {"job_id": job_id})
    assert not out.get("isError"), out
    assert resumed(client, job_id).status_code == 200  # no body at all
    after = lab["get"](job_id)
    assert resumes(after) == ["usage limit lifted at 18:00", "", ""]
    assert {k: after[k] for k in ("state", "detail", "runs")} == {k: before[k] for k in ("state", "detail", "runs")}
    row = lab["result"](job_id)
    assert row["automatic"] == {"start_retried": 0, "resumed": 3}
    assert not any(row["interventions"].values())


def test_resumes_do_not_spoil_a_job_that_reached_staging_alone(client, lab):
    job_id = lab["job"]("running")
    assert resumed(client, job_id, {"reason": "limit"}).status_code == 200
    lab["state"](job_id, "staged")
    row = lab["result"](job_id)
    assert row["alone"] is True and row["automatic"]["resumed"] == 1
    # every other row has the counts too, at zero
    other = lab["job"]("queued")
    assert lab["result"](other)["automatic"] == {"start_retried": 0, "resumed": 0}


@pytest.mark.parametrize("state", ["queued", "staged", "released", "failed", "cancelled"])
def test_other_states_are_refused_and_nothing_is_recorded(client, lab, state):
    job_id = lab["job"](state)
    r = resumed(client, job_id, {"reason": "x"})
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "WRONG_STATE"
    out = mcp(client, "record_resume", {"job_id": job_id})
    assert out.get("isError"), out
    job = lab["get"](job_id)
    assert resumes(job) == [] and job["state"] == state


@pytest.mark.parametrize("job_id", [999_999, 0, -1, 2**63, 10**30])
def test_unknown_jobs_are_404(client, job_id):
    r = resumed(client, job_id)
    assert r.status_code == 404, r.text
    assert mcp(client, "record_resume", {"job_id": job_id}).get("isError")


@pytest.mark.parametrize("body", [{"reason": ""}, {"reason": "x" * 201}, {"reason": "two\nlines"},
                                  {"reason": 5}, {"reason": "ok", "extra": 1}])
def test_reasons_have_the_same_limits_as_elsewhere(client, lab, body):
    job_id = lab["job"]("running")
    r = resumed(client, job_id, body)
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_REQUEST", r.text
    # the same body to a person's cancel is refused just as well (and cancels nothing)
    assert client.post(f"/jobs/{job_id}/cancel", json=body).status_code == 400
    assert mcp(client, "record_resume", {"job_id": job_id, **body}).get("isError")
    job = lab["get"](job_id)
    assert resumes(job) == [] and job["state"] == "running"


def test_writing_needs_the_write_scope(client, anonymous_client, server, lab):
    job_id = lab["job"]("running")
    assert resumed(anonymous_client, job_id).status_code == 401
    token = client.post("/auth/tokens", json={"name": unique("reader"), "scope": "read"})
    assert token.status_code == 201, token.text
    with make_client(server, {"Authorization": f"Bearer {token.json()['token']}"}) as reader:
        assert resumed(reader, job_id).status_code == 403
        r = reader.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                      "params": {"name": "record_resume", "arguments": {"job_id": job_id}}})
        assert r.status_code == 403 or r.json().get("result", {}).get("isError") or "error" in r.json(), r.text
    writer = client.post("/auth/tokens", json={"name": unique("writer"), "scope": "write"})
    assert writer.status_code == 201, writer.text
    with make_client(server, {"Authorization": f"Bearer {writer.json()['token']}"}) as http:
        assert resumed(http, job_id).status_code == 200
    assert len(resumes(lab["get"](job_id))) == 1


def test_the_tool_is_listed_with_job_id_and_an_optional_reason(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 200, r.text
    tool = next(t for t in r.json()["result"]["tools"] if t["name"] == "record_resume")
    schema = tool["inputSchema"]
    assert "job_id" in schema["properties"] and "reason" in schema["properties"]
    assert schema.get("required") == ["job_id"]


def test_concurrent_resumes_are_each_recorded(client, server, project, lab):
    job_id = lab["job"]("checking")
    answers = send_concurrently(server, [("POST", f"/jobs/{job_id}/resumed", {"json": {"reason": f"r{i}"}})
                                         for i in range(6)], headers=dict(project.auth_headers))
    assert [a.status_code for a in answers] == [200] * 6, [a.text for a in answers]
    assert sorted(resumes(lab["get"](job_id))) == [f"r{i}" for i in range(6)]
    assert lab["result"](job_id)["automatic"]["resumed"] == 6
