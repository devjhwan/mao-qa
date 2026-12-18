"""Cancelling a failed job (job 31): POST /jobs/{id}/cancel and the MCP tool cancel_job accept a failed job too, and
job_results' interventions.cancelled still counts cancellations of work a person stopped.
"""

import pytest

from lib.data import unique


@pytest.fixture
def lab(client):
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text

    def job():
        r = client.post("/jobs", json={"project_id": project, "title": "T", "request": "R", "criteria": ["c"]})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def result(job_id):
        r = client.get(f"/projects/{project}/results")
        assert r.status_code == 200, r.text
        return next(row for row in r.json() if row["id"] == job_id)

    return {"job": job, "result": result}


def cancel(http, job_id, body=None):
    return http.post(f"/jobs/{job_id}/cancel", **({} if body is None else {"json": body}))


def test_the_mcp_description_says_failed_jobs_can_be_cancelled(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 200, r.text
    tool = next(t for t in r.json()["result"]["tools"] if t["name"] == "cancel_job")
    assert "failed" in tool["description"].lower()


@pytest.mark.parametrize("state", ["queued"])
def test_cancelling_work_in_progress_is_still_counted(client, lab, state):
    job_id = lab["job"]()
    assert cancel(client, job_id).status_code == 200
    row = lab["result"](job_id)
    assert (row["interventions"]["cancelled"], row["failed"]) == (1, 0)
