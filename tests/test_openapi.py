import subprocess
import textwrap
import uuid
from pathlib import Path

import pytest

from lib.openapi import openapi_document
from lib.server import CONTAINER_SOURCE, Installation, Project, ProjectError, RunningProject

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


IMAGE = "python:3.13-slim"


def running(base_url: str, container: str = "unused", **fields) -> RunningProject:
    project = Project(id="fake", repo="o/fake", image=IMAGE, install="", run="", port=1, ready_path="/",
                      auth_headers={"Authorization": "Bearer qa"}, **fields)
    return RunningProject(project, base_url, container, Installation(IMAGE, Path(".")), Path("server.log"))


@pytest.fixture
def container():
    """A running container of the image with a project directory, for openapi_command."""
    name = f"mao-qa-test-{uuid.uuid4().hex[:12]}"
    subprocess.run(["docker", "run", "-d", "--name", name, "--init", "-w", CONTAINER_SOURCE, IMAGE,
                    "sleep", "infinity"], check=True, capture_output=True)
    yield name
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def test_document_from_openapi_path_sends_the_auth_header(fake_http):
    url, seen = fake_http(lambda *a: (200, DOC))
    assert openapi_document(running(url, openapi_path="/openapi.json")) == DOC
    assert seen[0][1] == "/openapi.json" and seen[0][2]["Authorization"] == "Bearer qa"


def test_document_path_that_does_not_answer_200_is_an_error(fake_http):
    url, _ = fake_http(lambda *a: (404, {}))
    with pytest.raises(ProjectError, match="answered 404"):
        openapi_document(running(url, openapi_path="/openapi.json"))


def test_project_without_a_document_source_is_an_error():
    with pytest.raises(ProjectError, match="no OpenAPI document"):
        openapi_document(running("http://unused"))


def test_document_from_openapi_command_runs_in_the_container(container):
    command = "python -c 'import json; print(json.dumps({\"openapi\": \"3.0.3\"}))'"
    assert openapi_document(running("http://unused", container, openapi_command=command)) == {"openapi": "3.0.3"}


def test_failing_openapi_command_is_an_error(container):
    with pytest.raises(ProjectError, match="exit code 4"):
        openapi_document(running("http://unused", container, openapi_command="exit 4"))


def sweep(pytester, url):
    """Run the sweep of lib/openapi.py against `url` in a separate pytest run."""
    pytester.makeconftest(textwrap.dedent(f"""
        import pytest
        from pathlib import Path
        from lib.openapi import openapi_schema
        from lib.server import Installation, Project, RunningProject

        @pytest.fixture
        def running_project():
            project = Project(id="fake", repo="o/fake", image="i", install="", run="", port=1, ready_path="/",
                              openapi_path="/openapi.json", auth_headers={{"Authorization": "Bearer qa"}})
            return RunningProject(project, {url!r}, "unused", Installation("i", Path(".")), Path("server.log"))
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
