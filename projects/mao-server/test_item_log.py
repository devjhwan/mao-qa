"""One log for projects, jobs and issues, and the title and body history of issues (job 57, issue #28).

Events have item_type, item_id, action, detail, actor and at; the server's own changes are by `system`, and no token
may be named so. Issues log created, edited (revision n), parent_changed, projects_changed, closed and reopened, and
GET /issues/{id} mixes in some actions of its jobs. GET /issues/{id}/revisions[/{rev}] and GET /projects/{id}.

Job moves the server makes only while it drives GitHub are written straight into the server's SQLite file. The
upgrade is checked on a second server started on a copy made to look like schema 15. Everything checked goes over HTTP.
"""

import json
import socket
import sqlite3
import subprocess
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

from lib.client import client as make_client, send_concurrently
from lib.data import unique
from lib.server import stop, wait_ready

ISSUE_ACTIONS = {"created", "edited", "parent_changed", "projects_changed", "closed", "reopened"}
EVENT_KEYS = {"id", "item_type", "item_id", "action", "detail", "actor", "at"}


@pytest.fixture(scope="module")
def db_path(running_project):
    return running_project.env["MAO_JOBS_DB_PATH"]


def _db(path, sql, args=()):
    with closing(sqlite3.connect(path, timeout=10)) as conn:
        with conn:
            return conn.execute(sql, args).lastrowid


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


# --- the mix of an issue's events


def test_an_issue_shows_only_the_milestones_of_its_own_jobs(client, lab, db_path):
    a = lab[0]
    issue, other = _issue(client, [a]), _issue(client, [a])

    def job(issue_id):
        r = client.post("/jobs", json={"project_id": a, "title": "J", "request": "R", "criteria": ["c"],
                                       "issue_id": issue_id})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def event(job_id, action, detail=""):
        return _db(db_path, "INSERT INTO events (item_type, item_id, action, detail, actor, at) "
                            "VALUES ('job', ?, ?, ?, 'system', '2026-12-18T00:00:00Z')", (str(job_id), action, detail))

    mine, theirs = job(issue), job(other)
    shown = [event(mine, "running"), event(mine, "checking", "test: pending"),
             event(mine, "checking", "needs a person to merge: changes .github/workflows/ci.yml"),
             event(mine, "amended", "{}"), event(mine, "note", "bug: x"), event(mine, "resumed"),
             event(mine, "checking", "QA: needs a person to merge"), event(mine, "staged"), event(mine, "released"),
             event(mine, "failed", "x"), event(theirs, "staged")]
    events = _events(client, issue)
    jobs = [(e["item_id"], e["action"], e["detail"]) for e in events if e["item_type"] == "job"]
    assert jobs == [(str(mine), "queued", ""),
                    (str(mine), "checking", "needs a person to merge: changes .github/workflows/ci.yml"),
                    (str(mine), "staged", ""), (str(mine), "released", ""), (str(mine), "failed", "x")]
    assert [e["id"] for e in events] == sorted(e["id"] for e in events)
    assert shown  # the ids are only there to keep the order readable

    # cancelling shows; moving the job to the other issue takes all of its events along
    assert client.post(f"/jobs/{mine}/cancel").status_code == 200
    assert [e["action"] for e in _events(client, issue) if e["item_type"] == "job"][-1] == "cancelled"
    assert client.put(f"/jobs/{mine}/issue", json={"issue_id": other}).status_code == 200
    assert [e for e in _events(client, issue) if e["item_type"] == "job"] == []
    assert {e["item_id"] for e in _events(client, other) if e["item_type"] == "job"} == {str(mine), str(theirs)}


def test_ids_of_different_item_types_are_not_mixed(client, db_path):
    """A project, a job and an issue may have the same id as text; each sees only its own events."""
    project = unique("qa")
    assert client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}",
                                          "routine_id": "trig_1"}).status_code == 201
    issue = _issue(client, [project])
    r = client.post("/jobs", json={"project_id": project, "title": "J", "request": "R", "criteria": ["c"]})
    job = r.json()["id"]
    # a project named after the issue's and the job's ids
    for item_id in {str(issue), str(job)}:
        if client.get(f"/projects/{item_id}").status_code == 404:
            assert client.post("/projects", json={"id": item_id, "name": "N", "repo": f"me/{unique('n')}",
                                                  "routine_id": "trig_1"}).status_code == 201
    # a job event under the issue's id, unlinked to it
    _db(db_path, "INSERT INTO events (item_type, item_id, action, detail, actor, at) "
                 "VALUES ('job', ?, 'staged', '', 'system', '2026-12-18T00:00:00Z')", (str(issue),))
    assert {(e["item_type"], e["item_id"]) for e in _events(client, issue)} == {("issue", str(issue))}
    for item_id in {str(issue), str(job)}:
        assert {(e["item_type"], e["item_id"]) for e in client.get(f"/projects/{item_id}").json()["events"]} \
            <= {("project", item_id)}
    assert {(e["item_type"], e["item_id"]) for e in client.get(f"/jobs/{job}").json()["events"]} == {("job", str(job))}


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


# --- the upgrade from schema 15


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def _second_server(running_project, db: Path):
    port = _free_port()
    env = running_project.env | {"MAO_PORT": str(port), "MAO_JOBS_DB_PATH": str(db)}
    log = db.with_suffix(".log")
    with log.open("ab") as out:
        process = subprocess.Popen(running_project.project.run, shell=True, cwd=running_project.source, env=env,
                                   stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        wait_ready(f"http://127.0.0.1:{port}/health", process, 60, log)
        with make_client(f"http://127.0.0.1:{port}", running_project.project.auth_headers) as http:
            yield http
    finally:
        stop(process)


OLD_EVENTS = [  # id, project_id, job_id, type, detail, actor, at  (job_id 0: the job made below)
    (3, "P", None, "project_created", "", None, "2026-01-01T00:00:00Z"),
    (5, "P", 0, "queued", "", "alice", "2026-01-01T00:01:00Z"),
    (6, "P", 0, "running", "", None, "2026-01-01T00:02:00Z"),
    (9, "P", None, "project_updated", '{"qa": false}', "alice", "2026-01-01T00:03:00Z"),
    (12, "P", 0, "checking", "needs a person to merge: x", None, "2026-01-01T00:04:00Z"),
    (13, "P", 0, "note", "bug: x", "bob", "2026-01-01T00:05:00Z"),
]


def test_a_schema_15_database_comes_out_in_the_new_shape(running_project, tmp_path):
    db = tmp_path / "jobs.db"
    with _second_server(running_project, db) as http:
        project = unique("old")
        assert http.post("/projects", json={"id": project, "name": "Old", "repo": f"me/{project}",
                                            "routine_id": "trig_1"}).status_code == 201
        issue = http.post("/issues", json={"project_ids": [project], "title": "Old title",
                                           "body": "old\nbody"}).json()["id"]
        bare = http.post("/issues", json={"project_ids": [project], "title": "Bare", "body": "x"}).json()["id"]
        job = http.post("/jobs", json={"project_id": project, "title": "J", "request": "R", "criteria": ["c"],
                                       "issue_id": issue}).json()["id"]
    with closing(sqlite3.connect(db)) as conn:
        conn.executescript(f"""
            DROP TABLE events; DROP TABLE issue_revisions; DROP TABLE notes; DROP TABLE grades;
            CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, job_id INTEGER,
                type TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', actor TEXT, at TEXT NOT NULL);
            CREATE INDEX idx_events_job ON events(job_id, id);
            CREATE TABLE grades (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL REFERENCES jobs(id),
                code TEXT NOT NULL CHECK (code IN ('before', 'final', 'single')), commit_sha TEXT NOT NULL,
                tests_commit TEXT NOT NULL, passed INTEGER NOT NULL, failed INTEGER NOT NULL,
                invalid INTEGER NOT NULL, at TEXT NOT NULL, actor TEXT);
            CREATE TABLE notes (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL REFERENCES jobs(id),
                run_id INTEGER REFERENCES runs(id), kind TEXT NOT NULL, label TEXT NOT NULL, text TEXT NOT NULL,
                at TEXT NOT NULL, actor TEXT, test TEXT);
            UPDATE issues SET updated_at = '2026-02-03T04:05:06Z' WHERE id = {issue};
            PRAGMA user_version = 15;
        """)
        conn.executemany("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [(i, project, job if j == 0 else None, t, d, a, at) for i, _, j, t, d, a, at in OLD_EVENTS])
        conn.execute("UPDATE sqlite_sequence SET seq = 40 WHERE name = 'events'")  # rows 14..40 were deleted
        sha = "a" * 40
        conn.execute("INSERT INTO grades VALUES (7, ?, 'single', ?, ?, 1, 0, 0, '2026-01-01T00:00:00Z', NULL)",
                     (job, sha, sha))
        conn.execute("INSERT INTO grades VALUES (8, ?, 'final', ?, ?, 2, 1, 0, '2026-01-01T00:00:00Z', 'alice')",
                     (job, sha, sha))
        conn.execute("INSERT INTO notes VALUES (4, ?, NULL, 'bug', 'x', 't', '2026-01-01T00:00:00Z', NULL, NULL)",
                     (job,))
        conn.commit()

    with _second_server(running_project, db) as http:
        expected_job = [{"id": i, "item_type": "job", "item_id": str(job), "action": t, "detail": d,
                         "actor": a or "system", "at": at} for i, _, j, t, d, a, at in OLD_EVENTS if j == 0]
        assert http.get(f"/jobs/{job}").json()["events"] == expected_job
        assert http.get(f"/projects/{project}").json()["events"] == [
            {"id": 3, "item_type": "project", "item_id": project, "action": "created", "detail": "",
             "actor": "system", "at": "2026-01-01T00:00:00Z"},
            {"id": 9, "item_type": "project", "item_id": project, "action": "updated", "detail": '{"qa": false}',
             "actor": "alice", "at": "2026-01-01T00:03:00Z"}]
        # no past issue event is invented; the issue sees its job's queued and needs-a-person stop
        assert [(e["item_type"], e["action"]) for e in http.get(f"/issues/{issue}").json()["events"]] == [
            ("job", "queued"), ("job", "checking")]
        # one revision per issue: its title and body as they are, by system, at its updated_at
        revs = http.get(f"/issues/{issue}/revisions").json()
        assert [(r["title"], r["actor"], r["at"]) for r in revs] == [("Old title", "system", "2026-02-03T04:05:06Z")]
        assert http.get(f"/issues/{issue}/revisions/{revs[0]['id']}").json()["body"] == "old\nbody"
        bare_revs = http.get(f"/issues/{bare}/revisions").json()
        assert [r["title"] for r in bare_revs] == ["Bare"]
        assert http.get(f"/issues/{bare}/revisions/{bare_revs[0]['id']}").json()["body"] == "x"
        grades = http.get(f"/projects/{project}/results").json()[0]["grades"]
        # an edit after the upgrade compares with the migrated revision
        assert http.patch(f"/issues/{issue}", json={"title": "Old title", "body": "old\nbody"}).status_code == 200
        r = http.patch(f"/issues/{issue}", json={"title": "New title"})
        assert r.status_code == 200, r.text
        edited = [e for e in http.get(f"/issues/{issue}").json()["events"] if e["item_type"] == "issue"]
        assert [e["action"] for e in edited] == ["edited"]
        assert edited[0]["id"] > 40, "an event id of a deleted row was used again"
        assert http.post(f"/jobs/{job}/cancel").json()["state"] == "cancelled"
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 16
        assert conn.execute("SELECT id, actor FROM grades ORDER BY id").fetchall() == [(7, "system"), (8, "alice")]
        assert conn.execute("SELECT id, actor FROM notes").fetchall() == [(4, "system")]
        assert conn.execute("SELECT COUNT(*) FROM events WHERE actor IS NULL").fetchone()[0] == 0
    assert grades  # the job's grades are still read after the upgrade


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
