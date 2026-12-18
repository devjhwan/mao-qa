"""Integer ids SQLite cannot store (job 17, issue #11): answered like an id that does not exist, never 500.

Checked over HTTP and over the MCP endpoint, which takes the same ids as tool arguments.
"""

import pytest

from lib.client import send_concurrently
from lib.data import unique

OUT = [2**63, 2**64, 10**30, -(2**63) - 1]  # outside SQLite's signed 64-bit INTEGER
KEPT = [0, -1, 2**63 - 1]                   # stored-range ids that do not exist: 404 as before
MISSING = 999_999
SHA = "a" * 40
USAGE = {"input_tokens": 1, "output_tokens": 1, "cache_write_tokens": 0, "cache_read_tokens": 0, "cost_usd": 0.1}


@pytest.fixture
def lab(client):
    """A new project with one job and one issue of it."""
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text
    job = client.post("/jobs", json={"project_id": project, "title": "T", "request": "R", "criteria": ["c"]})
    assert job.status_code == 201, job.text
    issue = client.post("/issues", json={"title": "I", "body": "B", "project_ids": [project]})
    assert issue.status_code == 201, issue.text
    return {"project": project, "job": job.json()["id"], "issue": issue.json()["id"]}


def answer(r):
    assert r.status_code != 500, r.text
    try:
        return r.status_code, r.json()["error"]["code"]
    except (ValueError, KeyError, TypeError):
        return r.status_code, None


def mcp(client, name, arguments):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": name, "arguments": arguments}})
    assert r.status_code == 200, r.text
    return r.json()["result"]


PATH_ROUTES = [  # method, path with {id}, body
    ("GET", "/jobs/{id}", None),
    ("PATCH", "/jobs/{id}", {"request": "Other"}),
    ("POST", "/jobs/{id}/cancel", None),
    ("POST", "/jobs/{id}/retry", {"reason": "again"}),
    ("POST", "/jobs/{id}/revise", {"change": "Change it", "criteria": ["it changed"]}),
    ("PUT", "/jobs/{id}/issue", {"issue_id": None}),
    ("POST", "/jobs/{id}/notes", {"kind": "bug", "label": "person", "text": "broke"}),
    ("POST", "/jobs/{id}/grades", {"code": "single", "commit_sha": SHA, "tests_commit": SHA, "passed": 1, "failed": 0}),
    ("PUT", "/runs/{id}/usage", USAGE),
    ("GET", "/issues/{id}", None),
    ("PATCH", "/issues/{id}", {"title": "Other"}),
    ("POST", "/issues/{id}/close", {"reason": "done"}),
    ("POST", "/issues/{id}/reopen", None),
]


@pytest.mark.parametrize("method, path, body", PATH_ROUTES)
def test_path_ids_out_of_range_answer_like_missing(client, method, path, body):
    missing = answer(client.request(method, path.format(id=MISSING), json=body))
    assert missing[0] == 404, missing
    for id_ in OUT + KEPT:
        assert answer(client.request(method, path.format(id=id_), json=body)) == missing, id_


def _body_cases(lab):
    """(method, path, body with {id} where the id goes) of every body id that refers to something stored."""
    new_job = {"project_id": lab["project"], "title": "T", "request": "R", "criteria": ["c"]}
    return [
        ("POST", "/jobs", {**new_job, "issue_id": "{id}"}),
        ("POST", "/jobs", {**new_job, "depends": ["{id}"]}),
        ("POST", "/jobs", {**new_job, "depends": [lab["job"], "{id}"]}),
        ("PUT", f"/jobs/{lab['job']}/issue", {"issue_id": "{id}"}),
        ("POST", f"/jobs/{lab['job']}/notes", {"kind": "verdict", "label": "real", "text": "t", "run_id": "{id}"}),
    ]


def _fill(body, id_):
    def one(v):
        return id_ if v == "{id}" else [one(x) for x in v] if isinstance(v, list) else v
    return {k: one(v) for k, v in body.items()}


def test_body_ids_out_of_range_answer_like_missing_and_store_nothing(client, lab):
    jobs_before = client.get("/jobs", params={"project_id": lab["project"], "size": 100}).json()["total_length"]
    for method, path, body in _body_cases(lab):
        missing = answer(client.request(method, path, json=_fill(body, MISSING)))
        assert missing[0] == 404, (path, body, missing)
        for id_ in OUT + KEPT:
            assert answer(client.request(method, path, json=_fill(body, id_))) == missing, (path, body, id_)
    assert client.get("/jobs", params={"project_id": lab["project"], "size": 100}).json()["total_length"] == jobs_before
    assert [e["action"] for e in client.get(f"/jobs/{lab['job']}").json()["events"]] == ["queued"]


def test_a_refused_out_of_range_issue_id_keeps_the_existing_link(client, lab):
    r = client.put(f"/jobs/{lab['job']}/issue", json={"issue_id": lab["issue"]})
    assert r.status_code == 200 and r.json()["issue_id"] == lab["issue"], r.text
    for id_ in OUT:
        assert answer(client.put(f"/jobs/{lab['job']}/issue", json={"issue_id": id_})) == (404, "ISSUE_NOT_FOUND")
    assert client.get(f"/jobs/{lab['job']}").json()["issue_id"] == lab["issue"]
    assert [j["id"] for j in client.get(f"/issues/{lab['issue']}").json()["jobs"]] == [lab["job"]]


def test_the_path_is_checked_before_an_out_of_range_body_id(client, lab):
    """A missing path id wins over an out-of-range body id, as it does over a small missing one."""
    big = 2**63
    assert answer(client.put(f"/jobs/{big}/issue", json={"issue_id": big})) == (404, "JOB_NOT_FOUND")
    assert answer(client.post(f"/jobs/{MISSING}/notes",
                              json={"kind": "verdict", "label": "real", "text": "t", "run_id": big})) \
        == (404, "JOB_NOT_FOUND")
    assert answer(client.post("/jobs", json={"project_id": unique("qa"), "title": "T", "request": "R",
                                             "criteria": ["c"], "issue_id": big, "depends": [big]})) \
        == (404, "PROJECT_NOT_FOUND")
    # Only a verdict note names a run, whatever the run id is.
    for id_ in (MISSING, big):
        assert answer(client.post(f"/jobs/{lab['job']}/notes",
                                  json={"kind": "bug", "label": "person", "text": "t", "run_id": id_})) \
            == (400, "NO_RUN")


def test_existing_ids_are_still_found(client, lab):
    """Regression: the shared lookup still finds stored rows by path and body id."""
    job, issue = lab["job"], lab["issue"]
    assert client.get(f"/jobs/{job}").json()["id"] == job
    assert client.get(f"/issues/{issue}").json()["id"] == issue
    r = client.post("/jobs", json={"project_id": lab["project"], "title": "T2", "request": "R", "criteria": ["c"],
                                   "depends": [job], "issue_id": issue})
    assert r.status_code == 201, r.text
    assert r.json()["depends"] == [job] and r.json()["issue_id"] == issue
    assert client.post(f"/jobs/{r.json()['id']}/cancel").json()["state"] == "cancelled"
    assert client.patch(f"/issues/{issue}", json={"title": "Other"}).json()["title"] == "Other"


@pytest.mark.parametrize("id_", ["abc", f"{2**63}x", "1.5", "9" * 5000])
def test_non_integer_or_unparsable_path_ids_stay_400(client, id_):
    for path in (f"/jobs/{id_}", f"/issues/{id_}"):
        assert answer(client.get(path)) == (400, "INVALID_REQUEST"), path


def test_mcp_tools_answer_out_of_range_ids_like_missing(client, lab):
    job = lab["job"]
    calls = [  # tool, arguments with {id}
        ("get_job", {"job_id": "{id}"}),
        ("cancel_job", {"job_id": "{id}"}),
        ("retry_job", {"job_id": "{id}"}),
        ("amend_job", {"job_id": "{id}", "request": "x"}),
        ("request_revision", {"job_id": "{id}", "change": "c", "criteria": ["c"]}),
        ("add_grade", {"job_id": "{id}", "code": "single", "commit_sha": SHA, "tests_commit": SHA,
                       "passed": 1, "failed": 0}),
        ("record_usage", {"run_id": "{id}", **USAGE}),
        ("get_issue", {"issue_id": "{id}"}),
        ("close_issue", {"issue_id": "{id}", "reason": "done"}),
        ("reopen_issue", {"issue_id": "{id}"}),
        ("set_job_issue", {"job_id": job, "issue_id": "{id}"}),
        ("add_note", {"job_id": job, "kind": "verdict", "label": "real", "text": "t", "run_id": "{id}"}),
        ("register_job", {"project_id": lab["project"], "title": "T", "request": "R", "criteria": ["c"],
                          "issue_id": "{id}"}),
        ("register_job", {"project_id": lab["project"], "title": "T", "request": "R", "criteria": ["c"],
                          "depends": ["{id}"]}),
    ]
    for tool, arguments in calls:
        missing = mcp(client, tool, _fill(arguments, MISSING))
        assert missing["isError"] is True and f"{MISSING} not found" in missing["content"][0]["text"], (tool, missing)
        for id_ in OUT:
            got = mcp(client, tool, _fill(arguments, id_))
            assert got["isError"] is True, (tool, id_, got)
            assert got["content"][0]["text"] == missing["content"][0]["text"].replace(str(MISSING), str(id_)), \
                (tool, id_, got)


def test_many_out_of_range_requests_at_once(client, server, lab, project):
    big = 2**63
    requests = [("GET", f"/jobs/{big + i}") for i in range(10)] + \
               [("PUT", f"/jobs/{lab['job']}/issue", {"json": {"issue_id": big + i}}) for i in range(10)] + \
               [("GET", f"/jobs/{lab['job']}")] * 5
    answers = send_concurrently(server, requests, headers=dict(project.auth_headers))
    assert [r.status_code for r in answers] == [404] * 20 + [200] * 5, [r.text for r in answers if r.status_code == 500]
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize("spelling", [f"+{2**63}", f"{2**63}.0", f" {2**63}", f"{-(2**64)}"])
def test_other_spellings_of_an_out_of_range_path_id_answer_like_missing(client, spelling):
    """The path parser takes these as integers; they get the missing answer and message, like a plain 2^63."""
    for path, code, noun in ((f"/jobs/{spelling}", "JOB_NOT_FOUND", "job"),
                             (f"/issues/{spelling}", "ISSUE_NOT_FOUND", "issue")):
        r = client.get(path)
        assert answer(r) == (404, code), path
        assert r.json()["error"]["message"].startswith(f"{noun} ") and r.json()["error"]["message"].endswith(" not found")
