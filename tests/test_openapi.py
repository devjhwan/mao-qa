import sys
import textwrap

import pytest

from lib.openapi import openapi_document
from lib.server import Project, ProjectError, RunningProject

DOC = {
    "openapi": "3.0.3",
    "info": {"title": "fake", "version": "1"},
    "paths": {
        "/items/{item_id}": {"get": {
            "parameters": [{"name": "item_id", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "responses": {"200": {"description": "ok"}},
        }},
        "/other": {"post": {"responses": {"201": {"description": "created"}}}},
    },
}


def running(base_url: str, **fields) -> RunningProject:
    project = Project(id="fake", repo="o/fake", install="", run="", port=1, ready_path="/",
                      auth_headers={"Authorization": "Bearer qa"}, **fields)
    return RunningProject(project, base_url, {"PATH": "/usr/bin:/bin"}, __import__("pathlib").Path("."))


def test_document_from_openapi_path_sends_the_auth_header(fake_http):
    url, seen = fake_http(lambda *a: (200, DOC))
    assert openapi_document(running(url, openapi_path="/openapi.json")) == DOC
    assert seen[0][1] == "/openapi.json" and seen[0][2]["Authorization"] == "Bearer qa"


def test_document_path_that_does_not_answer_200_is_an_error(fake_http):
    url, _ = fake_http(lambda *a: (404, {}))
    with pytest.raises(ProjectError, match="answered 404"):
        openapi_document(running(url, openapi_path="/openapi.json"))


def test_document_from_openapi_command():
    command = f"{sys.executable} -c 'import json; print(json.dumps({{\"openapi\": \"3.0.3\"}}))'"
    assert openapi_document(running("http://unused", openapi_command=command)) == {"openapi": "3.0.3"}


def test_failing_openapi_command_is_an_error():
    with pytest.raises(ProjectError, match="exit code 4"):
        openapi_document(running("http://unused", openapi_command="exit 4"))


def sweep(pytester, url):
    """Run the sweep of lib/openapi.py against `url` in a separate pytest run."""
    pytester.makeconftest(textwrap.dedent(f"""
        import pytest
        from pathlib import Path
        from lib.openapi import openapi_schema
        from lib.server import Project, RunningProject

        @pytest.fixture
        def running_project():
            project = Project(id="fake", repo="o/fake", install="", run="", port=1, ready_path="/",
                              openapi_path="/openapi.json", auth_headers={{"Authorization": "Bearer qa"}})
            return RunningProject(project, {url!r}, {{}}, Path("."))
    """))
    pytester.makepyfile(test_sweep="from lib.openapi import test_api_schema  # noqa: F401")
    return pytester.runpytest_inprocess("-p", "no:cacheprovider")


def answer_with(status_for_items):
    def answer(method, path, headers):
        if path == "/openapi.json":
            return 200, DOC
        return (status_for_items if path.startswith("/items/") else 201), {}
    return answer


@pytest.mark.parametrize("status", [400, 401, 404, 422])
def test_sweep_passes_on_client_errors_and_sends_the_auth_header(pytester, fake_http, status):
    url, seen = fake_http(answer_with(status))
    result = sweep(pytester, url)
    result.assert_outcomes(passed=1)
    calls = [(m, p, h) for m, p, h in seen if p != "/openapi.json"]
    assert {m for m, _, _ in calls} == {"GET", "POST"}
    assert all(h["Authorization"] == "Bearer qa" for _, _, h in calls)
    assert 0 < sum(1 for m, _, _ in calls if m == "GET") <= 10  # schemathesis-max-examples


def test_sweep_fails_on_a_server_error(pytester, fake_http):
    url, _ = fake_http(answer_with(500))
    result = sweep(pytester, url)
    assert result.ret != 0
    result.assert_outcomes(failed=1, passed=1)  # the failed operation, and the test around the operations
    result.stdout.fnmatch_lines(["*test_api_schema (label='GET /items/{item_id}')*", "*ST101 Server error*"])
