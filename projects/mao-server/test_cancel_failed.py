"""Cancelling a failed job (job 31): POST /jobs/{id}/cancel and the MCP tool cancel_job accept a failed job too, retry_job
still queues it again, and job_results' interventions.cancelled counts only cancellations of queued, running or checking
jobs (work a person stopped), not the clean-up of a failed one.

The server fails or runs a job only while it drives it on GitHub, which it cannot reach here, so such moves are written
straight into the server's SQLite file: the job's state and the event the server records with it. Everything checked
goes over HTTP or MCP.
"""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone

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


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def lab(client, db_path):
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text

    def job():
        r = client.post("/jobs", json={"project_id": project, "title": "T", "request": "R", "criteria": ["c"]})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def move(job_id, state, detail=""):
        """What the server's own set_state does: the state and an event of the same name."""
        _db(db_path, "UPDATE jobs SET state = ?, detail = ? WHERE id = ?", (state, detail, job_id))
        _db(db_path, "INSERT INTO events (item_type, item_id, action, detail, actor, at) VALUES ('job', ?, ?, ?, 'system', ?)",
            (str(job_id), state, detail, _now()))

    def failed_job(detail="no pull request in time"):
        job_id = job()
        move(job_id, "running")
        move(job_id, "failed", detail)
        return job_id

    def get(job_id):
        r = client.get(f"/jobs/{job_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def result(job_id):
        r = client.get(f"/projects/{project}/results")
        assert r.status_code == 200, r.text
        return next(row for row in r.json() if row["id"] == job_id)

    return {"project": project, "job": job, "move": move, "failed_job": failed_job, "get": get, "result": result}


def cancel(http, job_id, body=None):
    return http.post(f"/jobs/{job_id}/cancel", **({} if body is None else {"json": body}))


def mcp(http, name, arguments):
    r = http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def cancels(job):
    return [e["detail"] for e in job["events"] if e["action"] == "cancelled"]


# --- the request


@pytest.mark.parametrize("body, detail", [({"reason": "nobody will retry it"}, "nobody will retry it"),
                                          ({"reason": "  padded  "}, "padded"), ({}, ""), (None, "")])
def test_a_failed_job_is_cancelled_over_rest(client, lab, body, detail):
    job_id = lab["failed_job"]()
    r = cancel(client, job_id, body)
    assert r.status_code == 200, r.text
    assert (r.json()["state"], r.json()["detail"]) == ("cancelled", detail)
    job = lab["get"](job_id)
    assert job["state"] == "cancelled" and cancels(job) == [detail]
    # the failure stays in the history
    assert [e["detail"] for e in job["events"] if e["action"] == "failed"] == ["no pull request in time"]


@pytest.mark.parametrize("arguments, detail", [({"reason": "clean up"}, "clean up"), ({}, "")])
def test_a_failed_job_is_cancelled_over_mcp(client, lab, arguments, detail):
    job_id = lab["failed_job"]()
    out = mcp(client, "cancel_job", {"job_id": job_id, **arguments})
    assert not out.get("isError"), out
    job = lab["get"](job_id)
    assert (job["state"], job["detail"], cancels(job)) == ("cancelled", detail, [detail])


def test_the_mcp_description_says_failed_jobs_can_be_cancelled(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 200, r.text
    tool = next(t for t in r.json()["result"]["tools"] if t["name"] == "cancel_job")
    assert "failed" in tool["description"].lower()


@pytest.mark.parametrize("state", ["staged", "released", "cancelled"])
def test_other_states_are_still_refused_and_nothing_is_recorded(client, lab, state):
    job_id = lab["job"]()
    lab["move"](job_id, state)
    before = lab["get"](job_id)
    r = cancel(client, job_id, {"reason": "x"})
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "WRONG_STATE"
    assert mcp(client, "cancel_job", {"job_id": job_id}).get("isError")
    after = lab["get"](job_id)
    assert (after["state"], after["events"]) == (state, before["events"])


def test_a_failed_job_is_cancelled_once(client, lab):
    job_id = lab["failed_job"]()
    assert cancel(client, job_id, {"reason": "first"}).status_code == 200
    r = cancel(client, job_id, {"reason": "second"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "WRONG_STATE", r.text
    assert cancels(lab["get"](job_id)) == ["first"]


def test_two_cancels_of_one_failed_job_at_the_same_time(client, server, lab, running_project):
    job_id = lab["failed_job"]()
    answers = send_concurrently(server, [("POST", f"/jobs/{job_id}/cancel", {"json": {"reason": f"r{i}"}})
                                         for i in range(6)], headers=dict(client.headers))
    assert sorted(r.status_code for r in answers) == [200] + [409] * 5, [r.text for r in answers]
    job = lab["get"](job_id)
    assert job["state"] == "cancelled" and len(cancels(job)) == 1


def test_retry_after_cancelling_a_failed_job_queues_it_again(client, lab):
    job_id = lab["failed_job"]()
    assert cancel(client, job_id, {"reason": "clean up"}).status_code == 200
    r = client.post(f"/jobs/{job_id}/retry", json={"reason": "after all"})
    assert r.status_code == 200, r.text
    assert (r.json()["state"], r.json()["detail"]) == ("queued", "after all")
    # and a queued job is cancellable as before
    assert cancel(client, job_id).json()["state"] == "cancelled"
    out = mcp(client, "retry_job", {"job_id": job_id})
    assert not out.get("isError"), out
    assert lab["get"](job_id)["state"] == "queued"


# --- results


def test_cancelling_a_failed_job_is_not_counted_as_cancelled(client, lab):
    job_id = lab["failed_job"]()
    assert cancel(client, job_id, {"reason": "clean up"}).status_code == 200
    row = lab["result"](job_id)
    assert row["state"] == "cancelled"
    assert (row["interventions"]["cancelled"], row["failed"]) == (0, 1)


@pytest.mark.parametrize("state", ["queued", "running", "checking"])
def test_cancelling_work_in_progress_is_still_counted(client, lab, state):
    job_id = lab["job"]()
    if state != "queued":
        lab["move"](job_id, state)
    assert cancel(client, job_id).status_code == 200
    row = lab["result"](job_id)
    assert (row["interventions"]["cancelled"], row["failed"]) == (1, 0)


def test_a_mixed_history_counts_only_the_stops(client, lab):
    job_id = lab["failed_job"]()
    assert client.patch(f"/jobs/{job_id}", json={"request": "R2"}).status_code == 200  # amended while failed
    assert cancel(client, job_id, {"reason": "clean up"}).status_code == 200       # not counted
    assert client.post(f"/jobs/{job_id}/retry").status_code == 200
    lab["move"](job_id, "running")
    assert cancel(client, job_id, {"reason": "stop"}).status_code == 200            # counted
    assert client.post(f"/jobs/{job_id}/retry").status_code == 200
    lab["move"](job_id, "running")
    lab["move"](job_id, "failed", "the pull request was closed")
    assert mcp(client, "cancel_job", {"job_id": job_id}).get("isError") is not True  # not counted
    row = lab["result"](job_id)
    assert row["interventions"]["cancelled"] == 1
    assert row["failed"] == 2
    assert row["interventions"]["retried"] == 2


# --- security


def test_a_read_token_and_no_token_cannot_cancel_a_failed_job(client, anonymous_client, server, lab):
    job_id = lab["failed_job"]()
    r = client.post("/auth/tokens", json={"name": unique("reader"), "scope": "read"})
    assert r.status_code == 201, r.text
    with make_client(server, {"Authorization": f"Bearer {r.json()['token']}"}) as reader:
        assert cancel(reader, job_id).status_code == 403
        assert reader.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "cancel_job", "arguments": {"job_id": job_id}}}).status_code == 403
    assert cancel(anonymous_client, job_id).status_code == 401
    job = lab["get"](job_id)
    assert job["state"] == "failed" and cancels(job) == []


def test_a_write_token_can_cancel_a_failed_job(client, server, lab):
    job_id = lab["failed_job"]()
    r = client.post("/auth/tokens", json={"name": unique("writer"), "scope": "write"})
    assert r.status_code == 201, r.text
    with make_client(server, {"Authorization": f"Bearer {r.json()['token']}"}) as writer:
        assert cancel(writer, job_id, {"reason": "w"}).status_code == 200
    assert lab["get"](job_id)["state"] == "cancelled"
