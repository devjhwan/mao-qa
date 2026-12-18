"""ETag / 304 on every GET and optional If-Match on every PATCH (job 22, issue #15; W/ in If-Match, job 28).

Checked over HTTP and the MCP endpoint: the ETag is the quoted SHA-256 of the body, If-None-Match gives 304, every
PATCH (issues, jobs, projects) refuses a stale If-Match with 412 and changes nothing, MCP get_issue/get_job carry the
same etag and update_issue/amend_job take if_match. Also: concurrent writers with the same If-Match, a refused change
leaving the ETag valid, scopes, and that requests without the headers behave as before.
"""

import hashlib
import json

import pytest

from lib.client import client as make_client
from lib.client import send_concurrently
from lib.data import unique


def tag(data: bytes) -> str:
    return f'"{hashlib.sha256(data).hexdigest()}"'


def compact(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


@pytest.fixture
def lab(client):
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text
    return project


def new_issue(client, project, **extra):
    r = client.post("/issues", json={"project_ids": [project], "title": "I", "body": "B", **extra})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def new_job(client, project, **extra):
    r = client.post("/jobs", json={"project_id": project, "title": "T", "request": "R", "criteria": ["c"], **extra})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def etag_of(client, path):
    r = client.get(path)
    assert r.status_code == 200, r.text
    return r.headers["etag"]


def mcp(client, name, arguments):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    text = result["content"][0]["text"]
    return {"isError": True, "text": text} if result.get("isError") else json.loads(text)


# --- GET: ETag and 304 ---------------------------------------------------------------------------------------------

def test_every_get_has_a_strong_body_hash_etag_and_304_on_match(client, lab):
    issue = new_issue(client, lab)
    job = new_job(client, lab, issue_id=issue)
    paths = ["/health", "/projects", "/issues", f"/issues/{issue}", "/jobs", f"/jobs/{job}",
             f"/projects/{lab}/results", "/stats?unit=day", "/auth/tokens"]
    for path in paths:
        r = client.get(path)
        assert r.status_code == 200, (path, r.text)
        etag = r.headers["etag"]
        assert not etag.startswith("W/") and etag == tag(r.content), path
        again = client.get(path, headers={"If-None-Match": etag})
        assert again.status_code == 304, path
        assert again.content == b"" and again.headers["etag"] == etag, path
        other = client.get(path, headers={"If-None-Match": '"not-it"'})
        assert other.status_code == 200 and other.content, path


def test_if_none_match_lists_star_and_weak_form(client, lab):
    path = f"/issues/{new_issue(client, lab)}"
    etag = etag_of(client, path)
    for header in (f'"x", {etag}', f"W/{etag}", "*"):
        assert client.get(path, headers={"If-None-Match": header}).status_code == 304, header
    assert client.get(path, headers={"If-None-Match": etag.strip('"')}).status_code == 200


def test_errors_are_never_304(client, anonymous_client, lab):
    r = client.get("/issues/999999999", headers={"If-None-Match": "*"})
    assert r.status_code == 404 and r.json()["error"]
    r = anonymous_client.get(f"/issues/{new_issue(client, lab)}", headers={"If-None-Match": "*"})
    assert r.status_code == 401 and "title" not in r.text


def test_etag_follows_the_body_and_linked_items(client, lab):
    issue = new_issue(client, lab)
    job = new_job(client, lab, issue_id=issue)
    before = etag_of(client, f"/issues/{issue}")
    assert etag_of(client, f"/issues/{issue}") == before  # repeat: same
    assert client.post(f"/jobs/{job}/cancel", json={"reason": "qa"}).status_code == 200
    linked = etag_of(client, f"/issues/{issue}")
    assert linked != before  # the linked job's state is in the issue's detail
    assert client.patch(f"/issues/{issue}", json={"body": "B2"}).status_code == 200
    assert etag_of(client, f"/issues/{issue}") not in (before, linked)


# --- PATCH: If-Match ------------------------------------------------------------------------------------------------

def patches(client, lab):
    """(path, two different changes, field, how to read the field back) for each PATCH."""
    issue, job = new_issue(client, lab), new_job(client, lab)
    project_of = lambda: next(p for p in client.get("/projects").json() if p["id"] == lab)  # noqa: E731
    return [
        (f"/issues/{issue}", lambda: tag(client.get(f"/issues/{issue}").content),
         {"body": "one"}, {"body": "two"}, lambda: client.get(f"/issues/{issue}").json()["body"], "body"),
        (f"/jobs/{job}", lambda: tag(client.get(f"/jobs/{job}").content),
         {"request": "one"}, {"request": "two"}, lambda: client.get(f"/jobs/{job}").json()["request"], "request"),
        (f"/projects/{lab}", lambda: tag(compact(project_of())),
         {"name": "one"}, {"name": "two"}, lambda: project_of()["name"], "name"),
    ]


def test_if_match_match_mismatch_stale_and_absent_on_every_patch(client, lab):
    for path, current, first, second, read, field in patches(client, lab):
        etag = current()
        original = read()
        r = client.patch(path, json=first, headers={"If-Match": '"not-it"'})
        assert r.status_code == 412 and r.json()["error"]["code"] == "PRECONDITION_FAILED", (path, r.text)
        assert read() == original and current() == etag, path
        assert client.patch(path, json=first, headers={"If-Match": 'W/"not-it"'}).status_code == 412, path
        r = client.patch(path, json=first, headers={"If-Match": etag})
        assert r.status_code == 200, (path, r.text)
        assert read() == first[field]
        assert client.patch(path, json=second, headers={"If-Match": etag}).status_code == 412, path
        assert read() == first[field]
        assert client.patch(path, json=second, headers={"If-Match": f'"x", {current()}'}).status_code == 200, path
        assert client.patch(path, json=first, headers={"If-Match": "*"}).status_code == 200, path
        assert client.patch(path, json=second).status_code == 200, path  # no header: as before
        assert read() == second[field]


def test_if_match_on_a_missing_item_is_404(client):
    for path in ("/issues/999999999", "/jobs/999999999", f"/projects/{unique('none')}"):
        body = {"/issu": {"body": "x"}, "/jobs": {"request": "x"}, "/proj": {"name": "x"}}[path[:5]]
        assert client.patch(path, json=body, headers={"If-Match": "*"}).status_code == 404, path


def test_a_refused_change_leaves_the_etag_valid(client, lab):
    issue = new_issue(client, lab)
    etag = etag_of(client, f"/issues/{issue}")
    assert client.patch(f"/issues/{issue}", json={"parent_id": issue}, headers={"If-Match": etag}).status_code == 400
    assert client.patch(f"/issues/{issue}", json={"title": "ok"}, headers={"If-Match": etag}).status_code == 200

    job = new_job(client, lab)
    assert client.post(f"/jobs/{job}/cancel", json={"reason": "qa"}).status_code == 200
    etag = etag_of(client, f"/jobs/{job}")
    assert client.patch(f"/jobs/{job}", json={"request": "x"}, headers={"If-Match": etag}).status_code == 409
    assert client.patch(f"/jobs/{job}", json={"request": "x"}, headers={"If-Match": '"no"'}).status_code == 412
    assert client.get(f"/jobs/{job}").json()["request"] == "R"


def test_unicode_bodies_hash_the_same_for_get_and_if_match(client, lab):
    issue = new_issue(client, lab, title="제목 🎉  ", body="본문 é \u0000x")
    etag = etag_of(client, f"/issues/{issue}")
    assert client.patch(f"/issues/{issue}", json={"body": "ok"}, headers={"If-Match": etag}).status_code == 200


def test_concurrent_patches_with_the_same_if_match_let_exactly_one_through(client, server, project, lab):
    issue = new_issue(client, lab)
    etag = etag_of(client, f"/issues/{issue}")
    answers = send_concurrently(server, [("PATCH", f"/issues/{issue}", {"json": {"body": f"v{n}"},
                                                                        "headers": {"If-Match": etag}})
                                         for n in range(8)], headers=dict(project.auth_headers))
    codes = sorted(r.status_code for r in answers)
    assert codes == [200] + [412] * 7, codes
    winner = next(r for r in answers if r.status_code == 200).json()["body"]
    assert client.get(f"/issues/{issue}").json()["body"] == winner


# --- MCP ------------------------------------------------------------------------------------------------------------

def test_mcp_reads_carry_the_http_etag_and_updates_take_if_match(client, lab):
    issue = new_issue(client, lab)
    job = new_job(client, lab)
    for read, update, key, field, http in (("get_issue", "update_issue", "issue_id", "body", f"/issues/{issue}"),
                                           ("get_job", "amend_job", "job_id", "request", f"/jobs/{job}")):
        item = issue if key == "issue_id" else job
        got = mcp(client, read, {key: item})
        assert got["etag"] == etag_of(client, http), read
        r = mcp(client, update, {key: item, field: "stale", "if_match": '"not-it"'})
        assert r.get("isError") and "If-Match" in r["text"], (update, r)
        assert client.get(http).json()[field] != "stale"
        r = mcp(client, update, {key: item, field: "new", "if_match": got["etag"]})
        assert not r.get("isError") and r[field] == "new", (update, r)
        r = mcp(client, update, {key: item, field: "again", "if_match": got["etag"]})
        assert r.get("isError"), (update, r)
        assert mcp(client, update, {key: item, field: "free"})[field] == "free"  # no if_match: as before
        assert mcp(client, update, {key: item, field: "null", "if_match": None})[field] == "null"
        assert mcp(client, read, {key: item})["etag"] == etag_of(client, http) != got["etag"]


def test_mcp_tools_list_shows_if_match_only_on_update_tools(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    tools = {t["name"]: t["inputSchema"]["properties"] for t in r.json()["result"]["tools"]}
    assert "if_match" in tools["update_issue"] and "if_match" in tools["amend_job"]
    assert "if_match" not in tools["get_issue"] and "if_match" not in tools["register_job"]


def test_concurrent_mcp_updates_with_the_same_if_match(client, server, project, lab):
    issue = new_issue(client, lab)
    etag = mcp(client, "get_issue", {"issue_id": issue})["etag"]
    call = lambda n: {"json": {"jsonrpc": "2.0", "id": n, "method": "tools/call",  # noqa: E731
                               "params": {"name": "update_issue",
                                          "arguments": {"issue_id": issue, "body": f"m{n}", "if_match": etag}}}}
    answers = send_concurrently(server, [("POST", "/mcp", call(n)) for n in range(6)],
                                headers=dict(project.auth_headers))
    ok = [r for r in answers if not r.json()["result"].get("isError")]
    assert len(ok) == 1, [r.json() for r in answers]


# --- security -------------------------------------------------------------------------------------------------------

def test_a_matching_if_match_does_not_widen_scopes(client, server, lab):
    issue = new_issue(client, lab)
    tokens = {s: client.post("/auth/tokens", json={"name": unique("t"), "scope": s}).json()["token"]
              for s in ("read", "write")}
    with make_client(server, {"Authorization": f"Bearer {tokens['read']}"}) as reader, \
            make_client(server, {"Authorization": f"Bearer {tokens['write']}"}) as writer:
        etag = etag_of(reader, f"/issues/{issue}")
        assert etag == etag_of(client, f"/issues/{issue}")
        assert reader.get(f"/issues/{issue}", headers={"If-None-Match": etag}).status_code == 304
        assert reader.patch(f"/issues/{issue}", json={"body": "x"}, headers={"If-Match": etag}).status_code == 403
        assert writer.patch(f"/projects/{lab}", json={"name": "x"}, headers={"If-Match": "*"}).status_code == 403
    assert client.get(f"/issues/{issue}").json()["body"] == "B"


# --- If-Match ignores W/ (job 28): proxies such as Cloudflare hand clients W/"<hash>" -------------------------------

def test_weak_form_of_the_current_etag_passes_and_of_a_stale_one_is_412(client, lab):
    for path, current, first, second, read, field in patches(client, lab):
        stale = current()
        r = client.patch(path, json=first, headers={"If-Match": f"W/{stale}"})
        assert r.status_code == 200, (path, r.text)
        assert read() == first[field]
        assert not r.headers.get("etag", "").startswith("W/"), path  # still strong
        r = client.patch(path, json=second, headers={"If-Match": f"W/{stale}"})
        assert r.status_code == 412 and r.json()["error"]["code"] == "PRECONDITION_FAILED", (path, r.text)
        assert read() == first[field]
        fresh = current()
        assert client.patch(path, json=second, headers={"If-Match": f'W/"x", W/{fresh}'}).status_code == 200, path
        assert read() == second[field]


def test_weak_prefix_is_only_stripped_once_and_must_wrap_a_quoted_tag(client, lab):
    issue = new_issue(client, lab)
    path = f"/issues/{issue}"
    etag = etag_of(client, path)
    bare = etag.strip('"')
    for header in (f"W/W/{etag}", f"W/{bare}", bare, "W/", "W/*", f"X/{etag}"):
        r = client.patch(path, json={"body": "no"}, headers={"If-Match": header})
        assert r.status_code == 412, (header, r.text)
    assert client.get(path).json()["body"] == "B"
    assert etag_of(client, path) == etag


def test_gets_still_send_strong_etags_after_weak_if_match_writes(client, lab):
    issue = new_issue(client, lab)
    path = f"/issues/{issue}"
    etag = etag_of(client, path)
    assert client.patch(path, json={"body": "w"}, headers={"If-Match": f"W/{etag}"}).status_code == 200
    r = client.get(path)
    assert r.headers["etag"].startswith('"')
    assert client.get(path, headers={"If-None-Match": f"W/{r.headers['etag']}"}).status_code == 304


def test_concurrent_patches_with_the_same_weak_if_match_let_exactly_one_through(client, server, project, lab):
    issue = new_issue(client, lab)
    etag = etag_of(client, f"/issues/{issue}")
    answers = send_concurrently(server, [("PATCH", f"/issues/{issue}", {"json": {"body": f"v{n}"},
                                                                        "headers": {"If-Match": f"W/{etag}"}})
                                         for n in range(8)], headers=dict(project.auth_headers))
    codes = sorted(r.status_code for r in answers)
    assert codes == [200] + [412] * 7, codes


def test_mcp_if_match_accepts_the_weak_form_too(client, lab):
    issue, job = new_issue(client, lab), new_job(client, lab)
    for read, update, key, item, field in (("get_issue", "update_issue", "issue_id", issue, "body"),
                                           ("get_job", "amend_job", "job_id", job, "request")):
        etag = mcp(client, read, {key: item})["etag"]
        r = mcp(client, update, {key: item, field: "weak", "if_match": f"W/{etag}"})
        assert not r.get("isError") and r[field] == "weak", (update, r)
        r = mcp(client, update, {key: item, field: "stale", "if_match": f"W/{etag}"})
        assert r.get("isError") and "If-Match" in r["text"], (update, r)


def test_weak_if_match_does_not_widen_scopes(client, server, lab):
    issue = new_issue(client, lab)
    token = client.post("/auth/tokens", json={"name": unique("t"), "scope": "read"}).json()["token"]
    with make_client(server, {"Authorization": f"Bearer {token}"}) as reader:
        etag = etag_of(reader, f"/issues/{issue}")
        r = reader.patch(f"/issues/{issue}", json={"body": "x"}, headers={"If-Match": f"W/{etag}"})
        assert r.status_code == 403
    assert client.get(f"/issues/{issue}").json()["body"] == "B"
