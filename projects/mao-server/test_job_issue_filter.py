"""GET /jobs and MCP search_jobs filter by issue_id (job 36).

Checked over HTTP and the MCP endpoint, together with the features that link jobs to issues
(register with issue_id, PUT /jobs/{id}/issue, set_job_issue, GET /issues/{id}, child issues).
"""

import json

import pytest

from lib.data import unique

PAGE_FIELDS = {"page", "size", "content_length", "total_length", "total_pages"}


@pytest.fixture
def lab(client):
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text
    return project


def issue(client, project, parent=None):
    body = {"project_ids": [project], "title": "I", "body": "B"}
    if parent is not None:
        body["parent_id"] = parent
    r = client.post("/issues", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def job(client, project, issue_id=None):
    body = {"project_id": project, "title": "T", "request": "R", "criteria": ["c"]}
    if issue_id is not None:
        body["issue_id"] = issue_id
    r = client.post("/jobs", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def ids(client, **params):
    r = client.get("/jobs", params={"size": 100, **params})
    assert r.status_code == 200, r.text
    return [j["id"] for j in r.json()["contents"]]


def tool(client, name, **arguments):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def tool_ok(client, name, **arguments):
    result = tool(client, name, **arguments)
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


def test_filter_agrees_with_the_issue_details(client, lab):
    one, two = issue(client, lab), issue(client, lab)
    linked = [job(client, lab, one), job(client, lab, two), job(client, lab, one)]
    job(client, lab)
    for issue_id in (one, two):
        listed = ids(client, issue_id=issue_id)
        details = client.get(f"/issues/{issue_id}").json()["jobs"]
        assert sorted(listed) == [j["id"] for j in details] and listed == sorted(listed, reverse=True)
    assert set(linked) <= set(ids(client, project_id=lab))


def test_filter_follows_linking_and_unlinking(client, lab):
    one, two = issue(client, lab), issue(client, lab)
    a, b = job(client, lab, one), job(client, lab)
    r = client.put(f"/jobs/{b}/issue", json={"issue_id": one})
    assert r.status_code == 200, r.text
    assert ids(client, issue_id=one) == [b, a]
    tool_ok(client, "set_job_issue", job_id=a, issue_id=two)
    assert ids(client, issue_id=one) == [b] and ids(client, issue_id=two) == [a]
    assert client.put(f"/jobs/{b}/issue", json={"issue_id": None}).status_code == 200
    assert ids(client, issue_id=one) == []
    assert b in ids(client, project_id=lab)  # unlinked jobs still listed without the filter


def test_only_direct_links_not_child_issues(client, lab):
    parent = issue(client, lab)
    child = issue(client, lab, parent)
    a, b = job(client, lab, parent), job(client, lab, child)
    assert ids(client, issue_id=parent) == [a] and ids(client, issue_id=child) == [b]


def test_closed_issue_still_lists_its_jobs(client, lab):
    one = issue(client, lab)
    a = job(client, lab, one)
    assert client.post(f"/jobs/{a}/cancel").status_code == 200
    r = client.post(f"/issues/{one}/close", json={"reason": "done"})
    assert r.status_code == 200, r.text
    assert ids(client, issue_id=one) == [a]


def test_empty_page_has_the_page_fields(client, lab):
    r = client.get("/jobs", params={"issue_id": 2**62})
    assert r.status_code == 200
    body = r.json()
    assert body["contents"] == [] and PAGE_FIELDS <= body.keys() and body["total_length"] == 0


@pytest.mark.parametrize("raw", ["issue_id=+1", "issue_id=%201", "issue_id=1e0", "issue_id=0x1", "issue_id=null",
                                 "issue_id", "issue_id=%D9%A1"])
def test_odd_spellings_refused_like_a_bad_page(client, lab, raw):
    jobs = client.get(f"/jobs?{raw}")
    bad_page = client.get(f"/jobs?{raw.replace('issue_id', 'page')}")
    assert jobs.status_code == 400 == bad_page.status_code, jobs.text
    assert jobs.json()["error"]["code"] == bad_page.json()["error"]["code"]
    assert "issue_id" in jobs.json()["error"]["message"]


def test_anonymous_cannot_list_by_issue(anonymous_client, client, lab):
    job(client, lab, issue(client, lab))
    r = anonymous_client.get("/jobs", params={"issue_id": 1})
    assert r.status_code == 401 and "contents" not in r.text


def test_filtered_list_has_its_own_etag(client, lab):
    one = issue(client, lab)
    job(client, lab, one)
    r = client.get("/jobs", params={"issue_id": one})
    tag = r.headers["etag"]
    assert client.get("/jobs", params={"issue_id": one}, headers={"If-None-Match": tag}).status_code == 304
    job(client, lab, one)
    assert client.get("/jobs", params={"issue_id": one}, headers={"If-None-Match": tag}).status_code == 200


def test_mcp_search_jobs_agrees_with_http(client, lab):
    one = issue(client, lab)
    a, b = job(client, lab, one), job(client, lab, one)
    job(client, lab)
    for value in (one, str(one)):
        got = tool_ok(client, "search_jobs", issue_id=value, project_id=lab)
        assert [j["id"] for j in got["contents"]] == [b, a]
    second = tool_ok(client, "search_jobs", issue_id=one, size=1, page=2)
    assert [j["id"] for j in second["contents"]] == [a] and second["total_pages"] == 2
    for out in (2**63, -(2**63) - 1, 10**30):
        assert tool_ok(client, "search_jobs", issue_id=out)["contents"] == []
    assert b in [j["id"] for j in tool_ok(client, "search_jobs", issue_id=None, project_id=lab)["contents"]]


@pytest.mark.parametrize("value", [True, 1.0, 1.5, [1], {"id": 1}, ""])
def test_mcp_refuses_non_integer_issue(client, lab, value):
    result = tool(client, "search_jobs", issue_id=value)
    assert result.get("isError") and "issue_id" in result["content"][0]["text"]


def test_mcp_tool_describes_issue_id(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = {t["name"]: t for t in r.json()["result"]["tools"]}
    prop = tools["search_jobs"]["inputSchema"]["properties"]["issue_id"]
    assert {"type": "integer"} in prop.get("anyOf", [prop])
