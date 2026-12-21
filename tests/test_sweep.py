import json
import subprocess
import sys
import uuid

import pytest

from lib import LIMITS
from lib.result import part
from lib.server import CONTAINER_SOURCE, Project, ProjectError
from lib.sweep import PREFIX, junit_part, openapi_document, sweep

IMAGE = "python:3.13-slim"
DOC = {"openapi": "3.0.3", "info": {"title": "fake", "version": "1"}, "paths": {}}

# JUnit reports as `schemathesis run --report junit` writes them.
PASSED = """<?xml version="1.0" encoding="utf-8"?>
<testsuites errors="0" failures="0" skipped="0" tests="2" time="0.1">
  <testsuite name="schemathesis" hostname="vm" errors="0" failures="0" skipped="0" tests="2" time="0.1">
    <testcase name="GET /ok" time="0.02" />
    <testcase name="POST /items" time="0.08" />
  </testsuite>
</testsuites>"""
FAILURE = """1. Test Case ID: T9Z7et

- ST101 Server error

[500] Internal Server Error:

    `{}`

Reproduce with:

    curl -X GET -H 'Authorization: [Filtered]' http://127.0.0.1:18999/boom/1"""
FAILED = f"""<?xml version="1.0" encoding="utf-8"?>
<testsuites errors="1" failures="1" skipped="0" tests="3" time="1.0">
  <testsuite name="schemathesis" hostname="vm" errors="1" failures="1" skipped="0" tests="3" time="1.0">
    <testcase name="GET /ok" time="0.02" />
    <testcase name="GET /boom/{{n}}" time="0.98">
      <failure type="failure" message="ST101">{FAILURE}</failure>
    </testcase>
    <testcase name="PUT /broken" time="0.01">
      <error type="error" message="Unresolvable reference">Unresolvable reference: #/components/schemas/Gone</error>
    </testcase>
  </testsuite>
</testsuites>"""

# A stand-in CLI: records its arguments, copies cli.py.report (if there is one) to the --report-junit-path and
# exits with the code in cli.py.exit.
FAKE_CLI = """
import json, os, shutil, sys
args = sys.argv[1:]
json.dump(args, open(sys.argv[0] + ".args", "w"))
if os.path.exists(sys.argv[0] + ".report"):
    shutil.copy(sys.argv[0] + ".report", args[args.index("--report-junit-path") + 1])
sys.exit(int(open(sys.argv[0] + ".exit").read()))
"""


def make_project(**fields) -> Project:
    return Project(id="fake", repo="o/fake", image=IMAGE, install="", run="", port=1, ready_path="/",
                   auth_headers={"Authorization": "Bearer qa", "X-User-Id": "qa-user"}, **fields)


@pytest.fixture
def container():
    """A running container of the image with a project directory, for openapi_command."""
    name = f"mao-qa-test-{uuid.uuid4().hex[:12]}"
    subprocess.run(["docker", "run", "-d", "--name", name, "--init", "-w", CONTAINER_SOURCE, IMAGE,
                    "sleep", "infinity"], check=True, capture_output=True)
    yield name
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def fake_cli(tmp_path, report: str | None, code: int) -> list[str]:
    """The fake CLI's command: it writes `report` (None: no report) and exits with `code`."""
    script = tmp_path / "cli.py"
    script.write_text(FAKE_CLI)
    if report is not None:
        (tmp_path / "cli.py.report").write_text(report)
    (tmp_path / "cli.py.exit").write_text(str(code))
    return [sys.executable, str(script)]


def test_passing_run_counts_every_operation():
    assert junit_part(PASSED) == part({"passed": 2}, [], None)


def test_failing_operation_carries_the_cli_message_with_its_reproduction():
    result = junit_part(FAILED)
    assert result == part({"passed": 1, "failed": 1, "errors": 1},
                          [(PREFIX + "GET /boom/{n}", FAILURE),
                           (PREFIX + "PUT /broken", "Unresolvable reference: #/components/schemas/Gone")], None)
    assert "curl -X GET" in result["failures"][0]["message"]


def test_sweep_runs_the_cli_on_the_saved_document_against_the_project(fake_http, tmp_path):
    url, seen = fake_http(lambda *a: (200, DOC))
    cli = fake_cli(tmp_path, PASSED, 0)
    workdir = tmp_path / "work"
    workdir.mkdir()
    assert sweep(make_project(openapi_path="/openapi.json"), url, "unused", cli, workdir) == junit_part(PASSED)
    assert seen[0][1] == "/openapi.json" and seen[0][2]["Authorization"] == "Bearer qa"
    args = json.loads((tmp_path / "cli.py.args").read_text())
    assert json.loads((workdir / "openapi.json").read_text()) == DOC and args[0] == str(workdir / "openapi.json")
    assert args[args.index("--url") + 1] == url
    assert [args[i + 1] for i, a in enumerate(args) if a == "--header"] == ["Authorization: Bearer qa",
                                                                          "X-User-Id: qa-user"]
    for option, value in [("--phases", "fuzzing"), ("--mode", "all"), ("--checks", "not_a_server_error"),
                          ("--max-examples", str(LIMITS["schemathesis-max-examples"]))]:
        assert args[args.index(option) + 1] == value
    assert "--generation-deterministic" in args


def test_sweep_fails_with_the_failed_operations(fake_http, tmp_path):
    url, _ = fake_http(lambda *a: (200, DOC))
    assert sweep(make_project(openapi_path="/openapi.json"), url, "unused", fake_cli(tmp_path, FAILED, 1),
                 tmp_path) == junit_part(FAILED)


def test_project_without_a_document_is_a_setup_error(tmp_path):
    result = sweep(make_project(), "http://unused", "unused", fake_cli(tmp_path, PASSED, 0), tmp_path)
    assert result == part({}, [], "schemathesis: fake has no OpenAPI document: project.toml sets neither "
                                  "openapi_path nor openapi_command")


def test_document_that_does_not_answer_200_is_a_setup_error(fake_http, tmp_path):
    url, _ = fake_http(lambda *a: (404, {}))
    result = sweep(make_project(openapi_path="/openapi.json"), url, "unused", fake_cli(tmp_path, PASSED, 0), tmp_path)
    assert result == part({}, [], "schemathesis: /openapi.json answered 404")


@pytest.mark.parametrize("report", [None, PASSED], ids=["no report", "no failed operation"])
def test_cli_that_stops_without_a_verdict_is_a_setup_error(fake_http, tmp_path, report):
    url, _ = fake_http(lambda *a: (200, DOC))
    result = sweep(make_project(openapi_path="/openapi.json"), url, "unused", fake_cli(tmp_path, report, 2), tmp_path)
    assert result["counts"] == part({}, [], "x")["counts"] and result["failures"] == []
    assert result["setup_error"].startswith("schemathesis exited with code 2 without ")


def test_cli_that_cannot_start_is_a_setup_error(fake_http, tmp_path):
    url, _ = fake_http(lambda *a: (200, DOC))
    result = sweep(make_project(openapi_path="/openapi.json"), url, "unused", [str(tmp_path / "missing")], tmp_path)
    assert result["setup_error"].startswith("schemathesis could not start: ")


def test_document_from_openapi_command_runs_in_the_container(container):
    command = "python -c 'import json; print(json.dumps({\"openapi\": \"3.0.3\"}))'"
    document = openapi_document(make_project(openapi_command=command), "http://unused", container)
    assert json.loads(document) == {"openapi": "3.0.3"}


def test_failing_openapi_command_is_an_error(container):
    with pytest.raises(ProjectError, match="exit code 4"):
        openapi_document(make_project(openapi_command="exit 4"), "http://unused", container)
