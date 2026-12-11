"""Install, start and stop the project under test.

A project is described by projects/<id>/project.toml. Its source is the checkout named by
the QA_PROJECT_SOURCE environment variable (qa.yml sets it). The project gets its own virtual
environment, separate from the QA one, and is reached only over HTTP.
"""

import os
import signal
import subprocess
import sys
import time
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest

from lib import LIMITS

SOURCE_VARIABLE = "QA_PROJECT_SOURCE"
# Passed from the QA environment to the started project; everything else comes from project.toml.
PASSED_VARIABLES = ("HOME", "LANG", "LC_ALL", "TMPDIR")


class ProjectError(Exception):
    """The project could not be installed or started."""


@dataclass(frozen=True)
class Project:
    id: str
    repo: str
    install: str
    run: str
    port: int
    ready_path: str
    openapi_path: str | None = None
    openapi_command: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    auth_headers: dict[str, str] = field(default_factory=dict)


def load_project(directory: str | Path) -> Project:
    """Read <directory>/project.toml; the project id is the directory name."""
    directory = Path(directory)
    with (directory / "project.toml").open("rb") as f:
        data = tomllib.load(f)
    auth = data.pop("auth", {})
    project = Project(id=directory.name, auth_headers=auth.get("headers", {}), **data)
    if (project.openapi_path is None) == (project.openapi_command is None):
        raise ProjectError(f"{directory}/project.toml: set exactly one of openapi_path and openapi_command")
    return project


@dataclass(frozen=True)
class RunningProject:
    project: Project
    base_url: str
    env: dict[str, str]
    source: Path

    def run(self, command: str, timeout: float = 60) -> subprocess.CompletedProcess:
        """Run a shell command in the project's checkout with its virtual environment and run variables."""
        return subprocess.run(command, shell=True, cwd=self.source, env=self.env, capture_output=True,
                              text=True, timeout=timeout)


def _fill(value: str, port: int, tmp: Path) -> str:
    return value.replace("{port}", str(port)).replace("{tmp}", str(tmp))


def _venv_env(base: dict[str, str], venv: Path) -> dict[str, str]:
    env = {k: v for k, v in base.items() if k != "PYTHONHOME"}
    env["VIRTUAL_ENV"] = str(venv)
    env["PATH"] = os.pathsep.join([str(venv / "bin"), base.get("PATH", os.defpath)])
    return env


def _tail(text: str, lines: int = 40) -> str:
    return "\n".join(text.splitlines()[-lines:])


def install(project: Project, source: Path, venv: Path) -> None:
    """Create the project's own virtual environment and run its install command there."""
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, capture_output=True)
    env = _venv_env(dict(os.environ), venv)  # the QA environment's network settings, for pip
    try:
        done = subprocess.run(project.install, shell=True, cwd=source, env=env, capture_output=True, text=True,
                              timeout=LIMITS["install-timeout"])
    except subprocess.TimeoutExpired as exc:
        raise ProjectError(f"{project.id}: install did not finish in {exc.timeout} s: {project.install}") from exc
    if done.returncode != 0:
        raise ProjectError(f"{project.id}: install failed with exit code {done.returncode}: {project.install}\n"
                           + _tail(done.stdout + done.stderr))


def wait_ready(url: str, process: subprocess.Popen, timeout: float, log: Path) -> None:
    """Poll `url` until it answers 2xx. Fail if the process exits or the timeout passes."""
    deadline = time.monotonic() + timeout
    last = "no answer"
    with httpx.Client(timeout=2, trust_env=False) as http:
        while True:
            if process.poll() is not None:
                raise ProjectError(f"the project exited with code {process.returncode} before {url} answered\n"
                                   + _tail(log.read_text(errors="replace")))
            try:
                status = http.get(url).status_code
                if 200 <= status < 300:
                    return
                last = f"HTTP {status}"
            except httpx.HTTPError as exc:
                last = repr(exc)
            if time.monotonic() >= deadline:
                raise ProjectError(f"{url} did not answer 2xx within {timeout} s (last: {last})\n"
                                   + _tail(log.read_text(errors="replace")))
            time.sleep(0.2)


def stop(process: subprocess.Popen) -> None:
    """Stop the project and every process it started."""
    if process.poll() is not None:
        return
    os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()


@contextmanager
def run_project(project: Project, source: Path, workdir: Path,
                ready_timeout: float = LIMITS["ready-timeout"]) -> Iterator[RunningProject]:
    """Install the project, start it with its run variables, wait until it is ready, and stop it at the end."""
    venv, tmp = workdir / "venv", workdir / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    install(project, source, venv)
    base = {k: os.environ[k] for k in PASSED_VARIABLES if k in os.environ}
    base["PATH"] = os.environ.get("PATH", os.defpath)
    env = _venv_env(base, venv) | {k: _fill(v, project.port, tmp) for k, v in project.env.items()}
    base_url = f"http://127.0.0.1:{project.port}"
    log = workdir / "server.log"
    with log.open("wb") as out:
        process = subprocess.Popen(project.run, shell=True, cwd=source, env=env, stdout=out,
                                   stderr=subprocess.STDOUT, start_new_session=True)
    try:
        wait_ready(base_url + project.ready_path, process, ready_timeout, log)
        yield RunningProject(project, base_url, env, source)
    finally:
        stop(process)


def source_dir() -> Path:
    value = os.environ.get(SOURCE_VARIABLE)
    if not value or not Path(value).is_dir():
        raise ProjectError(f"set {SOURCE_VARIABLE} to the checkout of the project under test (got {value!r})")
    return Path(value).resolve()


def project_fixture(project: Project):
    """The session fixture `running_project` for a project's conftest.py."""

    @pytest.fixture(scope="session")
    def running_project(tmp_path_factory) -> Iterator[RunningProject]:
        with run_project(project, source_dir(), tmp_path_factory.mktemp(project.id)) as running:
            yield running

    return running_project
