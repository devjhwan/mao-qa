"""The stage of a job (job 40, issue #15): every job the REST API and the MCP tools return carries `stage`, one of
implement, ci, qa, merge, release, done, and a caller cannot set it.
"""

import json

import pytest

from lib.data import unique


def mcp(http, name, arguments):
    r = http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


@pytest.fixture
def lab(client):
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text

    def job():
        r = client.post("/jobs", json={"project_id": project, "title": "T", "request": "R", "criteria": ["c"]})
        assert r.status_code == 201, r.text
        return r.json()

    def get(job_id):
        r = client.get(f"/jobs/{job_id}")
        assert r.status_code == 200, r.text
        return r.json()

    return {"project": project, "job": job, "get": get}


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
