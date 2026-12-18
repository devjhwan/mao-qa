"""One log for projects, jobs and issues, and the title and body history of issues (job 57, issue #28).

Events have item_type, item_id, action, detail, actor and at; the server's own changes are by `system`, and no token
may be named so. Issues log created, edited (revision n), parent_changed, projects_changed, closed and reopened, and
GET /issues/{id} mixes in some actions of its jobs. GET /issues/{id}/revisions[/{rev}] and GET /projects/{id}.

Everything is set up and checked over HTTP and MCP; QA tests do not touch the server's database (issue #30).
"""

import json

import pytest

from lib.client import client as make_client, send_concurrently
from lib.data import unique

ISSUE_ACTIONS = {"created", "edited", "parent_changed", "projects_changed", "closed", "reopened"}
EVENT_KEYS = {"id", "item_type", "item_id", "action", "detail", "actor", "at"}


def _token(client, scope):
    r = client.post("/auth/tokens", json={"name": unique("qa"), "scope": scope})
    assert r.status_code == 201, r.text
    return r.json()["name"], {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def writer(client, server):
    name, headers = _token(client, "write")
    with make_client(server, headers) as http:
        http.token_name, http.base, http.qa_headers = name, server, headers
        yield http


@pytest.fixture
def lab(client):
    projects = []
    for _ in range(2):
        p = unique("qa")
        r = client.post("/projects", json={"id": p, "name": "QA", "repo": f"me/{p}", "routine_id": "trig_1"})
        assert r.status_code == 201, r.text
        projects.append(p)
    return projects


def _issue(http, projects, **extra):
    r = http.post("/issues", json={"project_ids": projects, "title": "T", "body": "B", **extra})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _events(http, issue_id):
    r = http.get(f"/issues/{issue_id}")
    assert r.status_code == 200, r.text
    return r.json()["events"]


def _own(http, issue_id):
    return [(e["action"], e["detail"]) for e in _events(http, issue_id) if e["item_type"] == "issue"]


def _revisions(http, issue_id):
    r = http.get(f"/issues/{issue_id}/revisions")
    assert r.status_code == 200, r.text
    return r.json()


# --- issue actions


def test_every_issue_action_is_logged_with_its_detail_and_the_token_name(writer, lab):
    a, b = lab
    parent = _issue(writer, [a])
    issue = _issue(writer, [a])
    assert writer.patch(f"/issues/{issue}", json={"title": "T", "body": "B"}).status_code == 200  # nothing changed
    assert writer.patch(f"/issues/{issue}", json={"body": "B2"}).status_code == 200
    assert writer.patch(f"/issues/{issue}", json={"title": "T3", "body": "B3"}).status_code == 200
    assert writer.patch(f"/issues/{issue}", json={"parent_id": parent}).status_code == 200
    assert writer.patch(f"/issues/{issue}", json={"parent_id": None}).status_code == 200
    assert writer.patch(f"/issues/{issue}", json={"project_ids": [a, b]}).status_code == 200
    assert writer.post(f"/issues/{issue}/close", json={"reason": "dropped"}).status_code == 200
    assert writer.post(f"/issues/{issue}/reopen").status_code == 200

    revs = _revisions(writer, issue)
    assert [(r["title"], r["actor"]) for r in revs] == [("T", writer.token_name), ("T", writer.token_name),
                                                         ("T3", writer.token_name)]
    events = _events(writer, issue)
    assert all(set(e) == EVENT_KEYS and e["item_type"] == "issue" and e["item_id"] == str(issue)
               and e["actor"] == writer.token_name for e in events), events
    assert [e["id"] for e in events] == sorted(e["id"] for e in events)
    assert [(e["action"], e["detail"]) for e in events] == [
        ("created", ""),
        ("edited", f"revision {revs[1]['id']}"),  # one row for title and body changed together
        ("edited", f"revision {revs[2]['id']}"),
        ("parent_changed", f"none → {parent}"),
        ("parent_changed", f"{parent} → none"),
        ("projects_changed", f"{a} → {a}, {b}"),
        ("closed", "dropped"),
        ("reopened", ""),
    ]
    # each revision holds the whole title and body after its change
    bodies = [writer.get(f"/issues/{issue}/revisions/{r['id']}").json() for r in revs]
    assert [(r["title"], r["body"]) for r in bodies] == [("T", "B"), ("T", "B2"), ("T3", "B3")]


def test_a_patch_that_changes_only_parent_or_projects_adds_no_revision(writer, lab):
    a, b = lab
    parent = _issue(writer, [a, b])
    issue = _issue(writer, [a])
    r = writer.patch(f"/issues/{issue}", json={"title": "T", "parent_id": parent, "project_ids": [b]})
    assert r.status_code == 200, r.text
    assert len(_revisions(writer, issue)) == 1
    assert _own(writer, issue) == [("created", ""), ("parent_changed", f"none → {parent}"),
                                   ("projects_changed", f"{a} → {b}")]


def test_refused_changes_log_nothing_and_store_no_revision(writer, client, lab):
    a, b = lab
    issue = _issue(writer, [a])
    child = _issue(writer, [a], parent_id=issue)
    before = (_events(writer, issue), _revisions(writer, issue))
    refused = [
        writer.patch(f"/issues/{issue}", json={"title": "new", "parent_id": child}),  # a cycle
        writer.patch(f"/issues/{issue}", json={"title": "new"}, headers={"If-Match": '"0000"'}),
        writer.patch(f"/issues/{issue}", json={"title": "new", "project_ids": ["no-such-project"]}),
        writer.patch(f"/issues/{issue}", json={"title": ""}),
        writer.post(f"/issues/{issue}/close", json={"reason": "done"}),  # an open child
        writer.post(f"/issues/{issue}/reopen"),  # not closed
        client.post(f"/issues/{issue}/close", json={"reason": "maybe"}),
    ]
    assert all(400 <= r.status_code < 500 for r in refused), [(r.status_code, r.text) for r in refused]
    assert (_events(writer, issue), _revisions(writer, issue)) == before


def test_concurrent_edits_each_get_their_own_revision(writer, lab):
    issue = _issue(writer, lab[:1])
    titles = [f"title {n}" for n in range(6)]
    responses = send_concurrently(writer.base, [("PATCH", f"/issues/{issue}", {"json": {"title": t}})
                                               for t in titles], writer.qa_headers)
    assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
    revs = _revisions(writer, issue)
    edited = [e["detail"] for e in _events(writer, issue) if e["action"] == "edited"]
    assert sorted(r["title"] for r in revs[1:]) == sorted(titles)
    assert edited == [f"revision {r['id']}" for r in revs[1:]]
    assert writer.get(f"/issues/{issue}").json()["title"] == revs[-1]["title"]


# --- revisions


def test_revision_endpoints_answer_404_for_what_is_not_this_issues(client, lab):
    issue, other = _issue(client, lab[:1]), _issue(client, lab[:1])
    rev = _revisions(client, issue)[0]
    assert set(rev) == {"id", "title", "actor", "at"}
    other_rev = _revisions(client, other)[0]["id"]
    got = client.get(f"/issues/{issue}/revisions/{rev['id']}")
    assert got.status_code == 200 and (got.json()["title"], got.json()["body"]) == ("T", "B")
    for path in (f"/issues/{issue}/revisions/{other_rev}", f"/issues/{issue}/revisions/{2**63}",
                 f"/issues/{issue}/revisions/0", f"/issues/{issue}/revisions/-1",
                 f"/issues/{2**63}/revisions/{rev['id']}", f"/issues/{2**63}/revisions", "/issues/999999999/revisions",
                 f"/issues/999999999/revisions/{rev['id']}", f"/issues/{2**70}/revisions/{2**70}"):
        r = client.get(path)
        assert r.status_code == 404 and set(r.json()) == {"error"}, (path, r.status_code, r.text)
    for path in (f"/issues/{issue}/revisions/x", f"/issues/{issue}/revisions/1.5", "/issues/x/revisions"):
        assert client.get(path).status_code == 400, path


def test_the_log_and_history_are_read_with_the_read_scope_and_not_without_a_token(client, server, anonymous_client,
                                                                                   lab):
    issue = _issue(client, lab[:1])
    rev = _revisions(client, issue)[0]["id"]
    paths = [f"/issues/{issue}", f"/issues/{issue}/revisions", f"/issues/{issue}/revisions/{rev}",
             f"/projects/{lab[0]}"]
    _, headers = _token(client, "read")
    with make_client(server, headers) as reader:
        assert [reader.get(p).status_code for p in paths] == [200] * len(paths)
        r = reader.patch(f"/issues/{issue}", json={"title": "by a reader"})
        assert r.status_code == 403, r.text
    assert [anonymous_client.get(p).status_code for p in paths] == [401] * len(paths)
    assert len(_revisions(client, issue)) == 1


# --- projects, jobs and the system name


def test_a_project_has_its_events_and_patch_still_takes_the_listed_etag(client):
    project = unique("qa")
    assert client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}",
                                          "routine_id": "trig_1"}).status_code == 201
    listed = client.get("/projects")
    assert client.patch(f"/projects/{project}", json={"description": "d"}).status_code == 200
    got = client.get(f"/projects/{project}")
    assert got.status_code == 200 and got.headers.get("etag")
    events = got.json()["events"]
    assert all(set(e) == EVENT_KEYS and (e["item_type"], e["item_id"]) == ("project", project) for e in events)
    assert [(e["action"], e["detail"]) for e in events] == [("created", ""), ("updated", '{"description": "d"}')]
    assert {k: v for k, v in got.json().items() if k != "events"} == \
        next(p for p in client.get("/projects").json() if p["id"] == project)
    assert listed.status_code == 200
    assert client.get(f"/projects/{unique('none')}").status_code == 404


@pytest.mark.parametrize("name", ["system", "  system  "])
def test_a_token_named_system_is_refused_like_other_bad_names(client, name):
    r = client.post("/auth/tokens", json={"name": name, "scope": "read"})
    bad = client.post("/auth/tokens", json={"name": "", "scope": "read"})
    assert (r.status_code, r.json()["error"]["code"]) == (400, bad.json()["error"]["code"]), r.text
    assert all(t["name"] != "system" for t in client.get("/auth/tokens").json())


def test_notes_carry_the_token_name(writer, lab):
    r = writer.post("/jobs", json={"project_id": lab[0], "title": "J", "request": "R", "criteria": ["c"]})
    job = r.json()["id"]
    r = writer.post(f"/jobs/{job}/notes", json={"kind": "bug", "label": "person", "text": "t"})
    assert r.status_code == 201 and r.json()["actor"] == writer.token_name, r.text
    events = writer.get(f"/jobs/{job}").json()["events"]
    assert [(e["action"], e["actor"], e["item_type"], e["item_id"]) for e in events] == [
        ("queued", writer.token_name, "job", str(job)), ("note", writer.token_name, "job", str(job))]
    assert all("type" not in e for e in events)


def _mcp(http, name, arguments):
    r = http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    out = r.json()["result"]
    assert not out.get("isError"), out
    return json.loads(out["content"][0]["text"])


def test_mcp_get_issue_and_get_job_carry_the_same_events_as_rest(client, lab):
    issue = _issue(client, lab[:1])
    assert client.patch(f"/issues/{issue}", json={"body": "changed"}).status_code == 200
    job = client.post("/jobs", json={"project_id": lab[0], "title": "J", "request": "R", "criteria": ["c"],
                                     "issue_id": issue}).json()["id"]
    assert _mcp(client, "get_issue", {"issue_id": issue})["events"] == _events(client, issue)
    assert _mcp(client, "get_job", {"job_id": job})["events"] == client.get(f"/jobs/{job}").json()["events"]
    tools = {t["name"]: t["description"] for t in client.post("/mcp", json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()["result"]["tools"]}
    assert "action" in tools["get_job"] and "action" in tools["get_issue"]
