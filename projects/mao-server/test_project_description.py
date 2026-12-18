"""A description for projects (job 35).

`description` is optional plain text of at most 500 characters, line breaks kept, "" by default and for projects that
existed before. POST /projects and PATCH /projects/{id} set it (admin only, PATCH keeps If-Match), GET /projects and
MCP list_projects return it. Checked over HTTP and MCP: unusual text kept exactly, refused values changing nothing,
scopes, If-Match and concurrent writers.
"""

import hashlib
import json

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from lib.client import client as make_client
from lib.client import send_concurrently
from lib.data import unique


def new_project(client, **extra):
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1",
                                       **extra})
    assert r.status_code == 201, r.text
    return r.json()


def listed(client, project_id):
    r = client.get("/projects")
    assert r.status_code == 200, r.text
    return next(p for p in r.json() if p["id"] == project_id)


def mcp_projects(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": "list_projects", "arguments": {}}})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert not result.get("isError"), result
    return {p["id"]: p for p in json.loads(result["content"][0]["text"])}


def tag(obj) -> str:
    return '"%s"' % hashlib.sha256(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


# Text that must come back exactly as given: line breaks of every kind, edge spaces, non-ASCII at the limit.
KEPT = [
    "\r\n",
    "  leading and trailing  \n\n",
    "a\rb\r\nc\nd\u2028e\u2029f\tg",
    "가" * 500,
    "\U0001f680" * 500,
    "é" * 250,  # 500 code points: e + combining accent
    "<b>not html</b> & 'quotes' \"too\"",
    "'; DROP TABLE projects; --",
]


@pytest.mark.parametrize("text", KEPT)
def test_text_is_kept_exactly_on_create_patch_list_and_mcp(client, text):
    project = new_project(client, description=text)
    assert project["description"] == text
    assert listed(client, project["id"])["description"] == text
    assert mcp_projects(client)[project["id"]]["description"] == text
    other = new_project(client)
    r = client.patch(f"/projects/{other['id']}", json={"description": text})
    assert r.status_code == 200 and r.json()["description"] == text, r.text
    assert listed(client, other["id"]) == {**other, "description": text}


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(st.text(max_size=500))
def test_any_text_up_to_500_characters_round_trips(client, text):
    project = new_project(client, description=text)
    assert project["description"] == text
    assert listed(client, project["id"])["description"] == text


@pytest.mark.parametrize("value", [None, 1, 1.5, True, [], ["a"], {}, {"a": "b"}, "x" * 501, "가" * 501,
                                   "\U0001f680" * 501])
def test_refused_values_change_nothing(client, value):
    project_id = unique("qa")
    body = {"id": project_id, "name": "QA", "repo": f"me/{project_id}", "routine_id": "trig_1", "description": value}
    r = client.post("/projects", json=body)
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_REQUEST", r.text
    assert project_id not in {p["id"] for p in client.get("/projects").json()}

    project = new_project(client, description="before")
    r = client.patch(f"/projects/{project['id']}", json={"description": value, "name": "Changed"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_REQUEST", r.text
    assert listed(client, project["id"]) == project


def test_a_patch_refused_for_another_field_leaves_the_description(client):
    project = new_project(client, description="kept")
    for bad in ({"name": ""}, {"checks": []}, {"routine_id": "nope"}, {"unknown": 1}):
        r = client.patch(f"/projects/{project['id']}", json={"description": "changed", **bad})
        assert r.status_code == 400, (bad, r.text)
    assert listed(client, project["id"]) == project


def test_other_fields_and_repeated_patches_keep_or_replace_it(client):
    project = new_project(client, description="one\ntwo")
    r = client.patch(f"/projects/{project['id']}", json={"name": "Renamed", "qa": False, "checks": ["a"]})
    assert r.status_code == 200 and r.json()["description"] == "one\ntwo", r.text
    for _ in range(2):  # the same value twice, then cleared twice
        assert client.patch(f"/projects/{project['id']}", json={"description": "three"}).json()["description"] == "three"
    for _ in range(2):
        assert client.patch(f"/projects/{project['id']}", json={"description": ""}).json()["description"] == ""
    assert client.patch(f"/projects/{project['id']}", json={}).json()["description"] == ""
    assert listed(client, project["id"]) == {**project, "name": "Renamed", "qa": False, "checks": ["a"],
                                             "description": ""}


def test_a_duplicate_project_with_a_description_is_refused_and_the_first_kept(client):
    project = new_project(client, description="first")
    again = {k: project[k] for k in ("id", "name", "repo", "routine_id")}
    r = client.post("/projects", json={**again, "description": "second"})
    assert r.status_code == 409, r.text
    assert listed(client, project["id"])["description"] == "first"


def test_only_admin_sets_it_and_every_token_reads_it(client, anonymous_client, server):
    project = new_project(client, description="secret?")
    tokens = {s: client.post("/auth/tokens", json={"name": unique("t"), "scope": s}).json()["token"]
              for s in ("read", "write")}
    for scope, token in tokens.items():
        with make_client(server, {"Authorization": f"Bearer {token}"}) as other:
            r = other.patch(f"/projects/{project['id']}", json={"description": "by " + scope})
            assert r.status_code == 403, (scope, r.text)
            new_id = unique("qa")
            r = other.post("/projects", json={"id": new_id, "name": "Q", "repo": f"me/{new_id}",
                                              "routine_id": "trig_1", "description": "by " + scope})
            assert r.status_code == 403, (scope, r.text)
            assert listed(other, project["id"])["description"] == "secret?"
    assert anonymous_client.get("/projects").status_code == 401
    assert anonymous_client.patch(f"/projects/{project['id']}", json={"description": "x"}).status_code == 401
    assert listed(client, project["id"])["description"] == "secret?"


def test_if_match_covers_the_description(client):
    project = new_project(client, description="v1")
    old = tag(listed(client, project["id"]))
    r = client.patch(f"/projects/{project['id']}", json={"description": "v2"}, headers={"If-Match": old})
    assert r.status_code == 200, r.text
    r = client.patch(f"/projects/{project['id']}", json={"description": "v3"}, headers={"If-Match": old})
    assert r.status_code == 412, r.text
    current = listed(client, project["id"])
    assert current["description"] == "v2"
    r = client.patch(f"/projects/{project['id']}", json={"description": "v3"}, headers={"If-Match": tag(current)})
    assert r.status_code == 200 and r.json()["description"] == "v3", r.text


def test_concurrent_patches_leave_one_of_the_values(client, server, project):
    target = new_project(client)
    values = [f"value {i}\nline" for i in range(20)]
    answers = send_concurrently(server, [("PATCH", f"/projects/{target['id']}", {"json": {"description": v}})
                                         for v in values], headers=dict(project.auth_headers))
    assert all(r.status_code == 200 for r in answers), [r.text for r in answers if r.status_code != 200]
    final = listed(client, target["id"])
    assert final["description"] in values and final == {**target, "description": final["description"]}
    assert mcp_projects(client)[target["id"]]["description"] == final["description"]


def test_jobs_and_issues_still_work_for_a_project_with_a_description(client):
    project = new_project(client, description="line\nline")
    r = client.post("/jobs", json={"project_id": project["id"], "title": "T", "request": "R", "criteria": ["c"]})
    assert r.status_code == 201, r.text
    r = client.post("/issues", json={"project_ids": [project["id"]], "title": "I", "body": "B"})
    assert r.status_code == 201, r.text
    assert client.get(f"/projects/{project['id']}/results").status_code == 200

