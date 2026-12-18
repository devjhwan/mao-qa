"""Verdict notes per failed QA test, and job_results of QA and break runs (job 18, issue #4).

There is no HTTP way to make a QA session or a qa.yml check: the server makes them while it drives a job on GitHub,
which it cannot reach here. So the runs and checks are written straight into the server's SQLite file (as the flow
engine would); everything checked goes over HTTP or the MCP endpoint.
"""

import json
import sqlite3
from contextlib import closing

import pytest

from lib.client import send_concurrently
from lib.data import unique

SHA, SHA2 = "a" * 40, "b" * 40
T1 = "projects/mao-server/test_x.py::test_one"
T2 = "projects/mao-server/test_x.py::test_two[é-💥]"
T3 = "projects/mao-server/test_x.py::test_three"
NO_COUNTS = {"real": 0, "minor": 0, "wrong": 0, "unclassified": 0}


@pytest.fixture(scope="module")
def db_path(running_project):
    return running_project.env["MAO_JOBS_DB_PATH"]


def _seed(db_path, sql, args=()):
    with closing(sqlite3.connect(db_path, timeout=10)) as conn:
        with conn:
            return conn.execute(sql, args).lastrowid


def qa_result(failures, passed=None, setup_error=None):
    return {"project": "p", "sha": SHA, "passed": not failures and setup_error is None if passed is None else passed,
            "counts": {"passed": 1, "failed": len(failures), "errors": 0, "skipped": 0},
            "failures": [{"test": t, "message": "m"} for t in failures], "setup_error": setup_error}


@pytest.fixture
def lab(client, db_path):
    """A new project with one job; `run(kind)` and `check(run, result)` add runs and qa.yml checks to it."""
    project = unique("qa")
    r = client.post("/projects", json={"id": project, "name": "QA", "repo": f"me/{project}", "routine_id": "trig_1"})
    assert r.status_code == 201, r.text
    job = client.post("/jobs", json={"project_id": project, "title": "T", "request": "R", "criteria": ["c"]})
    assert job.status_code == 201, job.text
    job_id = job.json()["id"]

    def run(kind, summary="", job=job_id):
        return _seed(db_path, "INSERT INTO runs (job_id, kind, summary, key, started_at, head_sha)"
                              " VALUES (?, ?, ?, 'k', '2026-12-01T00:00:00Z', ?)", (job, kind, summary, SHA))

    def check(run_id, result, sha=SHA, error=None):
        passed = None if result is None else int(result["passed"])
        return _seed(db_path, "INSERT INTO qa_checks (run_id, sha, ref, started_at, passed, result, error)"
                              " VALUES (?, ?, 'main', '2026-12-01T00:00:00Z', ?, ?, ?)",
                     (run_id, sha, passed, None if result is None else json.dumps(result), error))

    def note(run_id, test, label="real", **extra):
        body = {"kind": "verdict", "label": label, "text": "t", "run_id": run_id, **extra}
        if test is not None:
            body["test"] = test
        return client.post(f"/jobs/{job_id}/notes", json=body)

    def attacks():
        r = client.get(f"/projects/{project}/results")
        assert r.status_code == 200, r.text
        return next(row for row in r.json() if row["id"] == job_id)["attacks"]

    return {"project": project, "job": job_id, "run": run, "check": check, "note": note, "attacks": attacks}


def code(r):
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


# --- broken: a name in failures[].test the server will not take


def test_a_failed_test_with_a_long_node_id_can_be_classified(lab):
    """Rule 3: `test` is the name exactly as in failures[].test, and the server checks it is among them.
    qa-result.json does not shorten test names (only messages, to 2000 characters), and a pytest node id of a
    parametrized test can be longer than that. Such a failure must be classifiable, not refused (422) forever."""
    long_test = "projects/mao-server/test_x.py::test_long[" + "x" * 2100 + "]"
    run = lab["run"]("qa")
    lab["check"](run, qa_result([long_test]))
    assert lab["attacks"]()[0]["found"] == [{"test": long_test, "class": None}]
    r = lab["note"](run, long_test)
    assert r.status_code == 201, r.text
    assert lab["attacks"]()[0]["found"] == [{"test": long_test, "class": "real"}]


# --- the request and the claims, over HTTP


def test_qa_run_results_from_first_check_with_latest_note_per_test(lab):
    run = lab["run"]("qa", summary="MAO-QA k DONE " + SHA)
    lab["check"](run, qa_result([T1, T2, T3]))
    lab["check"](run, qa_result(["later::only_here", T1]), sha=SHA2)  # a re-run while fixing: not counted
    assert lab["attacks"]() == [{"run_id": run, "verdict": "BROKEN",
                                 "found": [{"test": t, "class": None} for t in (T1, T2, T3)],
                                 "counts": {**NO_COUNTS, "unclassified": 3}}]
    for test, label in ((T1, "wrong"), (T2, "minor"), (T1, "real"), (T2, "minor")):
        assert lab["note"](run, test, label).status_code == 201
    assert code(lab["note"](run, "later::only_here")) == (400, "TEST_NOT_FAILED")
    assert lab["attacks"]() == [{"run_id": run, "verdict": "BROKEN",
                                 "found": [{"test": T1, "class": "real"}, {"test": T2, "class": "minor"},
                                           {"test": T3, "class": None}],
                                 "counts": {"real": 1, "minor": 1, "wrong": 0, "unclassified": 1}}]


def test_every_note_stays_as_history(client, lab):
    run = lab["run"]("qa")
    lab["check"](run, qa_result([T1]))
    for label in ("wrong", "minor", "real"):
        assert lab["note"](run, T1, label).json()["test"] == T1
    rows = client.get(f"/projects/{lab['project']}/results").json()
    notes = [n for row in rows for n in row["notes"] if n["kind"] == "verdict"]
    assert [(n["label"], n["test"], n["run_id"]) for n in notes] == [("wrong", T1, run), ("minor", T1, run),
                                                                      ("real", T1, run)]


def test_verdict_of_a_qa_run_comes_from_its_first_check_only(lab):
    held = lab["run"]("qa", summary="MAO-QA k BROKEN x")  # an old-style summary is not read for a qa run
    lab["check"](held, qa_result([]))
    lab["check"](held, qa_result([T1]), sha=SHA2)
    pending = lab["run"]("qa", summary="MAO-QA k HELD x")
    lab["check"](pending, None)
    none = lab["run"]("qa", summary="MAO-QA k HELD x")
    setup = lab["run"]("qa")
    lab["check"](setup, qa_result([], setup_error="install failed"))
    assert lab["attacks"]() == [
        {"run_id": held, "verdict": "HELD", "found": [], "counts": NO_COUNTS},
        {"run_id": pending, "verdict": None, "found": [], "counts": NO_COUNTS},
        {"run_id": none, "verdict": None, "found": [], "counts": NO_COUNTS},
        {"run_id": setup, "verdict": "BROKEN", "found": [], "counts": NO_COUNTS},
    ]
    for run in (held, pending, none, setup):  # nothing failed in the first check: nothing to classify
        assert code(lab["note"](run, T1)) == (400, "TEST_NOT_FAILED"), run


def test_the_four_refusals_store_nothing(client, lab):
    qa, brk = lab["run"]("qa"), lab["run"]("break", summary="MAO-BREAK k BROKEN x")
    lab["check"](qa, qa_result([T1]))
    job = lab["job"]
    cases = [
        ({"kind": "verdict", "label": "real", "text": "t", "run_id": qa}, "TEST_NEEDED"),
        ({"kind": "verdict", "label": "real", "text": "t", "run_id": qa, "test": None}, "TEST_NEEDED"),
        ({"kind": "verdict", "label": "real", "text": "t", "run_id": qa, "test": T1 + "x"}, "TEST_NOT_FAILED"),
        ({"kind": "verdict", "label": "real", "text": "t", "run_id": qa, "test": T1.upper()}, "TEST_NOT_FAILED"),
        ({"kind": "verdict", "label": "real", "text": "t", "run_id": brk, "test": T1}, "TEST_ON_BREAK"),
        ({"kind": "bug", "label": "person", "text": "t", "test": T1}, "NO_TEST"),
        ({"kind": "intervention", "label": "other", "text": "t", "test": T1}, "NO_TEST"),
        ({"kind": "hidden_tests", "label": "reviewed", "text": "t", "test": T1}, "NO_TEST"),
    ]
    for body, expected in cases:
        assert code(client.post(f"/jobs/{job}/notes", json=body)) == (400, expected), body
    # The existing refusals keep their codes, and come before the test checks.
    assert code(lab["note"](qa, T1, label="bogus")) == (400, "BAD_LABEL")
    assert code(lab["note"](None, T1)) == (400, "RUN_NEEDED")
    impl = lab["run"]("implement")
    assert code(lab["note"](impl, T1)) == (400, "WRONG_RUN")
    other = client.post("/jobs", json={"project_id": lab["project"], "title": "T", "request": "R", "criteria": ["c"]})
    foreign = lab["run"]("qa", job=other.json()["id"])
    lab["check"](foreign, qa_result([T1]))
    assert code(lab["note"](foreign, T1)) == (400, "WRONG_RUN")
    rows = client.get(f"/projects/{lab['project']}/results").json()
    assert [n for row in rows for n in row["notes"]] == []
    assert [e["action"] for e in client.get(f"/jobs/{job}").json()["events"]] == ["queued"]


def test_break_runs_keep_todays_shape_and_first_note(client, lab):
    held = lab["run"]("break", summary="MAO-BREAK k HELD done")
    broken = lab["run"]("break", summary="MAO-BREAK k BROKEN 3 bugs")
    odd = lab["run"]("break", summary="something else")
    for label in ("wrong", "real"):  # break runs: the first note is the class
        r = lab["note"](broken, None, label)
        assert r.status_code == 201 and r.json()["test"] is None, r.text
    assert lab["attacks"]() == [{"run_id": held, "verdict": "HELD", "class": None},
                                {"run_id": broken, "verdict": "BROKEN", "class": "wrong"},
                                {"run_id": odd, "verdict": None, "class": None}]


def test_break_and_qa_runs_of_one_job_side_by_side(lab):
    brk = lab["run"]("break", summary="MAO-BREAK k BROKEN x")
    qa = lab["run"]("qa")
    lab["check"](qa, qa_result([T1]))
    assert lab["note"](brk, None, "minor").status_code == 201
    assert lab["note"](qa, T1, "wrong").status_code == 201
    assert lab["attacks"]() == [{"run_id": brk, "verdict": "BROKEN", "class": "minor"},
                                {"run_id": qa, "verdict": "BROKEN", "found": [{"test": T1, "class": "wrong"}],
                                 "counts": {"real": 0, "minor": 0, "wrong": 1, "unclassified": 0}}]


def test_odd_failures_in_a_stored_result_do_not_break_results(lab):
    """failures[] is only checked to be a list when the result is read; any entries must not make a 500."""
    run = lab["run"]("qa")
    result = qa_result([T1])
    result["failures"] += [{"message": "no test"}, {"test": T1, "message": "again"}, {"test": 7, "message": "m"}]
    lab["check"](run, result)
    attack = lab["attacks"]()[0]
    assert attack["verdict"] == "BROKEN" and {"test": T1, "class": None} in attack["found"]
    assert [f["test"] for f in attack["found"]].count(T1) == 1  # one problem per test, even if listed twice
    assert lab["note"](run, T1).status_code == 201
    assert lab["attacks"]()[0]["counts"]["real"] == 1


def test_notes_on_the_same_test_at_the_same_time(client, server, project, lab):
    run = lab["run"]("qa")
    lab["check"](run, qa_result([T1, T2]))
    body = {"kind": "verdict", "text": "t", "run_id": run}
    requests = [("POST", f"/jobs/{lab['job']}/notes", {"json": {**body, "label": label, "test": test}})
                for test in (T1, T2) for label in ("real", "minor", "wrong")] * 3
    answers = send_concurrently(server, requests, headers=dict(project.auth_headers))
    assert [r.status_code for r in answers] == [201] * len(requests), [r.text for r in answers]
    latest = {}
    for r in sorted(answers, key=lambda r: r.json()["id"]):
        latest[r.json()["test"]] = r.json()["label"]
    found = lab["attacks"]()[0]["found"]
    assert found == [{"test": T1, "class": latest[T1]}, {"test": T2, "class": latest[T2]}]
    rows = client.get(f"/projects/{lab['project']}/results").json()
    assert len([n for row in rows for n in row["notes"]]) == len(requests)


def test_reading_needs_auth_and_writing_needs_write_scope(client, anonymous_client, lab):
    run = lab["run"]("qa")
    lab["check"](run, qa_result([T1]))
    body = {"kind": "verdict", "label": "real", "text": "t", "run_id": run, "test": T1}
    assert anonymous_client.post(f"/jobs/{lab['job']}/notes", json=body).status_code == 401
    assert anonymous_client.get(f"/projects/{lab['project']}/results").status_code == 401
    token = client.post("/auth/tokens", json={"name": unique("reader"), "scope": "read"})
    assert token.status_code == 201, token.text
    reader = {"Authorization": f"Bearer {token.json()['token']}"}
    assert client.post(f"/jobs/{lab['job']}/notes", json=body, headers=reader).status_code == 403
    assert client.get(f"/projects/{lab['project']}/results", headers=reader).status_code == 200
    assert lab["attacks"]()[0]["counts"]["unclassified"] == 1


# --- MCP


def test_add_note_tool_takes_test_and_refuses_like_http(client, lab):
    run, brk = lab["run"]("qa"), lab["run"]("break", summary="MAO-BREAK k BROKEN x")
    lab["check"](run, qa_result([T1]))
    tools = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()["result"]["tools"]
    add_note = next(t for t in tools if t["name"] == "add_note")
    assert "test" in add_note["inputSchema"]["properties"]
    base = {"job_id": lab["job"], "kind": "verdict", "label": "minor", "text": "t"}
    ok = mcp(client, "add_note", {**base, "run_id": run, "test": T1})
    assert ok.get("isError") is not True, ok
    for arguments in ({**base, "run_id": run}, {**base, "run_id": run, "test": T2},
                      {**base, "run_id": brk, "test": T1}, {**base, "kind": "bug", "label": "person", "test": T1}):
        assert mcp(client, "add_note", arguments)["isError"] is True, arguments
    results = mcp(client, "job_results", {"project_id": lab["project"]})
    assert results.get("isError") is not True, results
    assert '"minor": 1' in results["content"][0]["text"] or "'minor': 1" in results["content"][0]["text"]
