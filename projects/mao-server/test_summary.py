"""The summary of a job (job 43, issue #27).

`summary` is optional plain text for people, at most 1000 characters, line breaks kept, "" by default and for jobs
stored before it existed. POST /jobs and MCP register_job set it; PATCH /jobs/{id} and MCP amend_job change it
(omitted keeps it, "" clears it), alone also on staged and released jobs. Every job returned carries it, and it never
reaches the text sent to sessions. Engine-only states are written straight into the server's SQLite file; everything
checked goes over HTTP or MCP.
"""

import json
import socket
import sqlite3
import subprocess
from contextlib import closing

import pytest

from lib.client import client as make_client
from lib.client import send_concurrently
from lib.data import unique
from lib.server import stop, wait_ready

DESCRIPTION = "A short summary in Korean for people: what the job changes and why; not sent to sessions"
KEPT = ["\r\n", "  edges  \n\n", "a\rb\r\nc\nd\u2028e\tf", "가" * 1000, "\U0001f680" * 1000, "e\u0301" * 500]
REFUSED = [None, 5, True, 1.5, ["요약"], {"k": "v"}, "가" * 1001, "a" * 1001]


@pytest.fixture(scope="module")
def db_path(running_project):
    return running_project.env["MAO_JOBS_DB_PATH"]


def _db(path, sql, args=()):
    with closing(sqlite3.connect(path, timeout=10)) as conn:
        with conn:
            conn.execute(sql, args)


def mcp_raw(http, name, arguments):
    r = http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def mcp(http, name, arguments):
    result = mcp_raw(http, name, arguments)
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


@pytest.fixture
def lab(client, db_path):
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text

    def job(**extra):
        r = client.post("/jobs", json={"project_id": project, "title": "T", "request": "R", "criteria": ["c"], **extra})
        assert r.status_code == 201, r.text
        return r.json()

    def put(job_id, state, stage="implement", detail=""):
        _db(db_path, "UPDATE jobs SET state = ?, stage = ?, detail = ? WHERE id = ?", (state, stage, detail, job_id))

    def get(job_id):
        r = client.get(f"/jobs/{job_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def count():
        return len(client.get("/jobs", params={"project_id": project, "size": 100}).json()["contents"])

    return {"project": project, "job": job, "put": put, "get": get, "count": count}


# --- register


@pytest.mark.parametrize("text", KEPT, ids=range(len(KEPT)))
def test_a_summary_is_kept_exactly_over_rest_and_mcp(client, lab, text):
    job = lab["job"](summary=text)
    assert job["summary"] == text
    assert lab["get"](job["id"])["summary"] == text
    registered = mcp(client, "register_job", {"project_id": lab["project"], "title": "T", "request": "R",
                                              "criteria": ["c"], "summary": text})
    assert mcp(client, "get_job", {"job_id": registered["id"]})["summary"] == text


def test_without_a_summary_it_is_empty(client, lab):
    assert lab["job"]()["summary"] == ""
    assert mcp(client, "register_job", {"project_id": lab["project"], "title": "T", "request": "R",
                                        "criteria": ["c"]})["summary"] == ""


@pytest.mark.parametrize("value", REFUSED, ids=lambda v: type(v).__name__ + str(len(v) if isinstance(v, str) else ""))
def test_a_wrong_summary_registers_nothing(client, lab, value):
    before = lab["count"]()
    r = client.post("/jobs", json={"project_id": lab["project"], "title": "T", "request": "R", "criteria": ["c"],
                                   "summary": value})
    assert r.status_code == 400, r.text
    # the same shape as any other invalid field, e.g. a project description
    other = client.post("/projects", json={"id": unique("qa"), "name": "Q", "repo": "me/x", "routine_id": "trig_1",
                                           "description": value})
    assert other.status_code == 400, other.text
    assert r.json()["error"]["code"] == other.json()["error"]["code"] == "INVALID_REQUEST"
    assert set(r.json()) == set(other.json()) and set(r.json()["error"]) == set(other.json()["error"])
    assert "summary" in r.json()["error"]["message"]
    result = mcp_raw(client, "register_job", {"project_id": lab["project"], "title": "T", "request": "R",
                                              "criteria": ["c"], "summary": value})
    assert result.get("isError"), result
    assert lab["count"]() == before


def test_the_tools_describe_the_parameter(client):
    tools = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()["result"]["tools"]
    schemas = {t["name"]: t["inputSchema"]["properties"] for t in tools}
    for name in ("register_job", "amend_job"):
        assert schemas[name]["summary"]["description"] == DESCRIPTION
        assert schemas[name]["summary"]["maxLength"] == 1000


# --- amend


@pytest.mark.parametrize("state", ["queued", "running", "checking", "failed", "staged", "released"])
@pytest.mark.parametrize("over", ["rest", "mcp"])
def test_the_summary_alone_is_amended_in_every_state_but_cancelled(client, lab, state, over):
    job_id = lab["job"](summary="old")["id"]
    stage = {"staged": "release", "released": "done", "checking": "ci"}.get(state, "implement")
    lab["put"](job_id, state, stage, "waiting" if state in ("checking", "failed") else "")
    before = lab["get"](job_id)
    if over == "rest":
        r = client.patch(f"/jobs/{job_id}", json={"summary": "새 요약\n두 번째 줄"})
        assert r.status_code == 200, r.text
        amended = r.json()
    else:
        amended = mcp(client, "amend_job", {"job_id": job_id, "summary": "새 요약\n두 번째 줄"})
    assert amended["summary"] == "새 요약\n두 번째 줄"
    after = lab["get"](job_id)
    for key in ("state", "stage", "detail", "request", "criteria", "title"):
        assert after[key] == before[key], key
    amends = [e for e in after["events"] if e["type"] == "amended"]
    assert [json.loads(e["detail"]) for e in amends] == [{"summary": "old"}]


@pytest.mark.parametrize("over", ["rest", "mcp"])
def test_a_cancelled_job_keeps_its_summary(client, lab, over):
    job_id = lab["job"](summary="old")["id"]
    assert client.post(f"/jobs/{job_id}/cancel", json={"reason": "stop"}).json()["summary"] == "old"
    if over == "rest":
        assert client.patch(f"/jobs/{job_id}", json={"summary": "new"}).status_code == 409
    else:
        assert mcp_raw(client, "amend_job", {"job_id": job_id, "summary": "new"}).get("isError")
    assert lab["get"](job_id)["summary"] == "old"


@pytest.mark.parametrize("state", ["staged", "released"])
@pytest.mark.parametrize("body", [{"request": "R2"}, {"criteria": ["d"]}, {"request": "R2", "summary": "s"},
                                  {"criteria": ["d"], "summary": "s"}])
def test_on_staging_request_and_criteria_stay_closed_even_with_a_summary(client, lab, state, body):
    job_id = lab["job"](summary="old")["id"]
    lab["put"](job_id, state, "release" if state == "staged" else "done")
    before = lab["get"](job_id)
    r = client.patch(f"/jobs/{job_id}", json=body)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "WRONG_STATE"
    assert mcp_raw(client, "amend_job", {"job_id": job_id, **body}).get("isError")
    assert lab["get"](job_id) == before


def test_summary_together_with_request_and_what_is_omitted_stays(client, lab):
    job_id = lab["job"](summary="first")["id"]
    r = client.patch(f"/jobs/{job_id}", json={"request": "R2", "summary": "second"})
    assert r.status_code == 200, r.text
    assert (r.json()["request"], r.json()["summary"]) == ("R2", "second")
    r = client.patch(f"/jobs/{job_id}", json={"criteria": ["d"]})
    assert r.json()["summary"] == "second"
    assert mcp(client, "amend_job", {"job_id": job_id, "request": "R3"})["summary"] == "second"
    assert mcp(client, "amend_job", {"job_id": job_id, "summary": ""})["summary"] == ""
    events = [json.loads(e["detail"]) for e in lab["get"](job_id)["events"] if e["type"] == "amended"]
    assert events == [{"request": "R", "summary": "first"}, {"criteria": ["c"]}, {"request": "R2"},
                      {"summary": "second"}]


@pytest.mark.parametrize("value", REFUSED, ids=lambda v: type(v).__name__ + str(len(v) if isinstance(v, str) else ""))
def test_a_wrong_summary_amends_nothing(client, lab, value):
    job_id = lab["job"](summary="old")["id"]
    lab["put"](job_id, "released", "done")
    before = lab["get"](job_id)
    r = client.patch(f"/jobs/{job_id}", json={"summary": value})
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "INVALID_REQUEST"
    assert mcp_raw(client, "amend_job", {"job_id": job_id, "summary": value}).get("isError")
    assert lab["get"](job_id) == before


def test_an_empty_amend_is_still_refused(client, lab):
    job_id = lab["job"]()["id"]
    assert client.patch(f"/jobs/{job_id}", json={}).status_code == 400
    result = mcp_raw(client, "amend_job", {"job_id": job_id})
    assert result.get("isError"), result


def test_if_match_covers_the_summary(client, lab):
    job_id = lab["job"](summary="v1")["id"]
    tag = client.get(f"/jobs/{job_id}").headers["etag"]
    assert client.patch(f"/jobs/{job_id}", json={"summary": "v2"}, headers={"If-Match": tag}).status_code == 200
    r = client.patch(f"/jobs/{job_id}", json={"summary": "v3"}, headers={"If-Match": tag})
    assert r.status_code == 412, r.text
    assert lab["get"](job_id)["summary"] == "v2"


def test_concurrent_summary_amends_each_leave_one_record(client, lab, server, project):
    job_id = lab["job"](summary="s0")["id"]
    lab["put"](job_id, "staged", "release")
    texts = [f"s{i}" for i in range(1, 9)]
    answers = send_concurrently(server, [("PATCH", f"/jobs/{job_id}", {"json": {"summary": t}}) for t in texts],
                                headers=dict(project.auth_headers))
    assert [a.status_code for a in answers] == [200] * len(texts)
    job = lab["get"](job_id)
    assert job["summary"] in texts and job["state"] == "staged"
    previous = [json.loads(e["detail"])["summary"] for e in job["events"] if e["type"] == "amended"]
    # every change recorded the value it replaced: a chain from s0 to the final one
    assert previous[0] == "s0" and len(previous) == len(set(previous)) == len(texts)


# --- every job that comes back, and who may change it


def test_every_way_a_job_comes_back_carries_its_summary(client, lab):
    job = lab["job"](summary="요약")
    job_id = job["id"]
    items = client.get("/jobs", params={"project_id": lab["project"]}).json()["contents"]
    assert [j["summary"] for j in items if j["id"] == job_id] == ["요약"]
    found = mcp(client, "search_jobs", {"project_id": lab["project"]})["contents"]
    assert [j["summary"] for j in found if j["id"] == job_id] == ["요약"]
    assert mcp(client, "get_job", {"job_id": job_id})["summary"] == "요약"
    assert mcp(client, "cancel_job", {"job_id": job_id, "reason": "x"})["summary"] == "요약"
    assert mcp(client, "retry_job", {"job_id": job_id})["summary"] == "요약"
    assert client.post(f"/jobs/{job_id}/cancel", json={"reason": "x"}).json()["summary"] == "요약"
    assert client.post(f"/jobs/{job_id}/retry").json()["summary"] == "요약"


def test_a_revision_starts_without_the_summary_and_its_request_never_has_it(client, lab):
    secret = "사람만 읽는 요약 " + unique("s")
    job_id = lab["job"](summary=secret)["id"]
    lab["put"](job_id, "staged", "release")
    r = client.post(f"/jobs/{job_id}/revise", json={"change": "Change X", "criteria": ["c"]})
    assert r.status_code == 201, r.text
    revision = r.json()
    assert revision["summary"] == ""
    assert secret not in revision["request"]  # the request is what the implementation session gets
    assert lab["get"](job_id)["summary"] == secret


def test_only_writers_change_it_and_every_token_reads_it(client, anonymous_client, server, lab):
    job_id = lab["job"](summary="kept")["id"]
    lab["put"](job_id, "released", "done")
    token = client.post("/auth/tokens", json={"name": unique("t"), "scope": "read"}).json()["token"]
    with make_client(server, {"Authorization": f"Bearer {token}"}) as reader:
        assert reader.patch(f"/jobs/{job_id}", json={"summary": "by reader"}).status_code == 403
        r = reader.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "amend_job", "arguments": {"job_id": job_id, "summary": "by reader"}}})
        assert r.status_code == 403 or r.json()["result"].get("isError"), r.text
        assert reader.get(f"/jobs/{job_id}").json()["summary"] == "kept"
    assert anonymous_client.patch(f"/jobs/{job_id}", json={"summary": "x"}).status_code == 401
    assert anonymous_client.get(f"/jobs/{job_id}").status_code == 401
    assert lab["get"](job_id)["summary"] == "kept"


# --- a database from before summaries


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_jobs_of_a_previous_database_read_as_empty(client, lab, running_project, tmp_path):
    """Schema 14 is schema 15 without jobs.summary: copy the server's database, take it back, start a second server on
    the copy. Stored jobs read as "", can then be given one, and the copy comes back at the server's version."""
    stored = [lab["job"](summary="dropped"), lab["job"]()]
    lab["put"](stored[1]["id"], "released", "done")
    old_db = tmp_path / "old.db"
    with closing(sqlite3.connect(running_project.env["MAO_JOBS_DB_PATH"], timeout=10)) as src, \
            closing(sqlite3.connect(old_db)) as dst:
        src.backup(dst)
        version = dst.execute("PRAGMA user_version").fetchone()[0]
        assert version >= 15
        dst.execute("ALTER TABLE jobs DROP COLUMN summary")
        dst.execute("PRAGMA user_version = 14")
        dst.commit()
    port = _free_port()
    env = {**running_project.env, "MAO_PORT": str(port), "MAO_JOBS_DB_PATH": str(old_db)}
    log = tmp_path / "server.log"
    with log.open("wb") as out:
        process = subprocess.Popen(running_project.project.run, shell=True, cwd=running_project.source, env=env,
                                   stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        wait_ready(f"http://127.0.0.1:{port}/health", process, 60, log)
        with make_client(f"http://127.0.0.1:{port}", dict(running_project.project.auth_headers)) as upgraded:
            for job in stored:
                got = upgraded.get(f"/jobs/{job['id']}").json()
                assert got["summary"] == "", got
                assert got["request"] == job["request"]
            r = upgraded.patch(f"/jobs/{stored[1]['id']}", json={"summary": "after upgrade"})
            assert r.status_code == 200 and r.json()["summary"] == "after upgrade", r.text
    finally:
        stop(process)
    with closing(sqlite3.connect(old_db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == version
