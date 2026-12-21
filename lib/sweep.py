"""The OpenAPI sweep: the Schemathesis CLI over every operation of the running project's OpenAPI document.

qa.yml runs it under lib.serve, which starts the project, with the pinned CLI after the second `--`:

    python -m lib.serve projects/<id> --setup-error-out PART \\
        -- python -m lib.sweep projects/<id> --out PART -- uvx schemathesis@<version> run

It saves the document (fetched from openapi_path, or printed by openapi_command in the project's container) to a
file, runs the CLI on it against QA_BASE_URL with the project's auth headers and the settings below, and turns the
CLI's JUnit XML report into the qa-result part `schemathesis` (lib/result.py). For now an operation fails only on a
server error (5xx) answer. When there is no document or the CLI writes no report, the part is a setup error.
"""

import argparse
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from lib import LIMITS, result
from lib.client import auth_headers, client
from lib.server import CONTAINER_SOURCE, Project, ProjectError, load_project

# Only the fuzzing phase, so --max-examples bounds the requests per operation. Valid and invalid data; the same
# commit always gets the same requests, so a verdict can be reproduced.
OPTIONS = ["--phases", "fuzzing", "--mode", "all", "--generation-deterministic",
           "--max-examples", str(LIMITS["schemathesis-max-examples"]), "--checks", "not_a_server_error",
           "--workers", "1", "--no-color"]
# Every failure's test name starts with this, then the operation (for example "schemathesis › POST /bookings").
PREFIX = "schemathesis › "
OUTPUT_LINES = 40


def openapi_document(project: Project, base_url: str, container: str) -> str:
    """The OpenAPI document served at openapi_path, or printed by openapi_command when the project serves none."""
    if project.openapi_path is None and project.openapi_command is None:
        raise ProjectError(f"{project.id} has no OpenAPI document: project.toml sets neither openapi_path nor openapi_command")
    if project.openapi_path is not None:
        with client(base_url, auth_headers(project)) as http:
            r = http.get(project.openapi_path)
        if r.status_code != 200:
            raise ProjectError(f"{project.openapi_path} answered {r.status_code}")
        return r.text
    done = subprocess.run(["docker", "exec", "-w", CONTAINER_SOURCE, container, "sh", "-c", project.openapi_command],
                          capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise ProjectError(f"openapi_command failed with exit code {done.returncode}\n{done.stderr[-2000:]}")
    return done.stdout


def command(cli: list[str], document: Path, base_url: str, project: Project, junit: Path) -> list[str]:
    """The CLI command line: the document, the running project, its auth headers, the settings and the report."""
    headers = [arg for name, value in auth_headers(project).items() for arg in ("--header", f"{name}: {value}")]
    return [*cli, str(document), "--url", base_url, *headers, *OPTIONS,
            "--report", "junit", "--report-junit-path", str(junit)]


def junit_part(xml: str) -> dict:
    """The qa-result part from the CLI's JUnit XML: one test per operation, failed with the CLI's message
    (the failure and the curl command that reproduces it)."""
    counts, failures = dict.fromkeys(result.OUTCOMES, 0), []
    for case in ET.fromstring(xml).iter("testcase"):
        found = {kind: case.findall(kind) for kind in ("failure", "error", "skipped")}
        outcome = "failed" if found["failure"] else "errors" if found["error"] else \
            "skipped" if found["skipped"] else "passed"
        counts[outcome] += 1
        if outcome in ("failed", "errors"):
            text = "\n\n".join((e.text or e.get("message") or "").strip()
                               for e in found["failure"] + found["error"])
            failures.append((PREFIX + case.get("name", ""), text))
    return result.part(counts, failures, None)


def _tail(text: str) -> str:
    return "\n".join(text.splitlines()[-OUTPUT_LINES:])


def sweep(project: Project, base_url: str, container: str, cli: list[str], workdir: Path) -> dict:
    """Run the CLI against the running project and return the part."""
    try:
        document = workdir / "openapi.json"
        document.write_text(openapi_document(project, base_url, container), encoding="utf-8")
    except (ProjectError, OSError, subprocess.SubprocessError) as exc:
        return result.part({}, [], f"schemathesis: {exc}")
    junit = workdir / "junit.xml"
    # The project runs on this machine: requests to it never go through a proxy. The CLI keeps a cache of past
    # failures in its working directory, which must not carry over from another run.
    no_proxy = ",".join(filter(None, [os.environ.get("NO_PROXY"), "127.0.0.1", "localhost"]))
    env = os.environ | {"NO_PROXY": no_proxy, "no_proxy": no_proxy}
    try:
        done = subprocess.run(command(cli, document, base_url, project, junit), cwd=workdir, env=env,
                              capture_output=True, text=True)
    except OSError as exc:
        return result.part({}, [], f"schemathesis could not start: {exc}")
    print(done.stdout, done.stderr, sep="\n")
    try:
        part = junit_part(junit.read_text(encoding="utf-8"))
    except (OSError, ET.ParseError):
        return result.part({}, [], f"schemathesis exited with code {done.returncode} without a JUnit report\n"
                                   + _tail(done.stdout + done.stderr))
    if done.returncode != 0 and part["passed"]:
        return result.part({}, [], f"schemathesis exited with code {done.returncode} without a failed operation\n"
                                   + _tail(done.stdout + done.stderr))
    return part


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Schemathesis CLI against the project lib.serve started")
    parser.add_argument("project_dir", help="the project's directory, projects/<id>")
    parser.add_argument("--out", required=True, metavar="PATH", help="write the qa-result part here")
    parser.add_argument("cli", nargs="+", help="the CLI's run command, after --")
    args = parser.parse_args(argv)
    project = load_project(args.project_dir)
    with tempfile.TemporaryDirectory(prefix="mao-qa-sweep-") as workdir:
        part = sweep(project, os.environ["QA_BASE_URL"], os.environ["QA_CONTAINER"], args.cli, Path(workdir))
    result.write(args.out, part)
    return 0 if part["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
