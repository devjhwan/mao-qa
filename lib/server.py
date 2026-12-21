"""Install, start and stop the project under test.

A project is described by projects/<id>/project.toml. Its source is the checkout named by
the QA_PROJECT_SOURCE environment variable (qa.yml sets it). The project runs in Docker
containers made from the image project.toml names, and is reached only over HTTP on its
published port. The install command runs once in a container of that image; the result is
kept as a local image, and every instance of the project is a container of that image.
"""

import os
import re
import subprocess
import time
import tomllib
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

import httpx
import pytest

from lib import LIMITS

SOURCE_VARIABLE = "QA_PROJECT_SOURCE"
# Passed from the QA environment to the project's commands; everything else comes from project.toml.
PASSED_VARIABLES = ("HOME", "LANG", "LC_ALL", "TMPDIR")
# Where the checkout and the run's {tmp} directory are mounted in a container.
CONTAINER_SOURCE = "/project"
CONTAINER_TMP = "/qa-tmp"
STOP_SECONDS = 10


class ProjectError(Exception):
    """The project could not be pulled, installed or started."""


@dataclass(frozen=True)
class Project:
    id: str
    repo: str
    image: str
    install: str
    run: str
    port: int
    ready_path: str
    openapi_path: str | None = None
    openapi_command: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    auth_headers: dict[str, str] = field(default_factory=dict)
    # Extra instances of the same install ([instances.<name>]), each with its own port and [env] overrides.
    instances: dict[str, "Project"] = field(default_factory=dict)


def load_project(directory: str | Path) -> Project:
    """Read <directory>/project.toml; the project id is the directory name."""
    directory = Path(directory)
    with (directory / "project.toml").open("rb") as f:
        data = tomllib.load(f)
    auth = data.pop("auth", {})
    instances = data.pop("instances", {})
    project = Project(id=directory.name, auth_headers=auth.get("headers", {}), **data)
    if project.openapi_path is not None and project.openapi_command is not None:
        raise ProjectError(f"{directory}/project.toml: set at most one of openapi_path and openapi_command")
    for name, settings in instances.items():
        # The name becomes part of a variable name (QA_BASE_URL_<NAME>, lib/serve.py).
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
            raise ProjectError(f"{directory}/project.toml: instance name {name!r} must be lower-case letters, digits and _")
        if "port" not in settings or settings.keys() - {"port", "env"}:
            raise ProjectError(f"{directory}/project.toml: [instances.{name}] takes port (required) and env")
    return replace(project, instances={
        name: replace(project, port=settings["port"], env=project.env | settings.get("env", {}))
        for name, settings in instances.items()})


@dataclass(frozen=True)
class Installation:
    """The project's image after its install command ran, and the checkout it was installed from."""
    image: str
    source: Path


@dataclass(frozen=True)
class RunningProject:
    project: Project
    base_url: str
    container: str
    installation: Installation
    log: Path

    def run(self, command: str, timeout: float = 60) -> subprocess.CompletedProcess:
        """Run a shell command in the project's container, in its checkout with its run variables."""
        return subprocess.run(["docker", "exec", "-w", CONTAINER_SOURCE, self.container, "sh", "-c", command],
                              capture_output=True, text=True, timeout=timeout)


def _tail(text: str, lines: int = 40) -> str:
    return "\n".join(text.splitlines()[-lines:])


def _docker(*args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise ProjectError("docker is not installed") from exc


def _env_args(project: Project) -> list[str]:
    """`docker -e` arguments: the passed variables, then [env] with {port} and {tmp} filled in."""
    env = {k: os.environ[k] for k in PASSED_VARIABLES if k in os.environ}
    env |= {k: v.replace("{port}", str(project.port)).replace("{tmp}", CONTAINER_TMP) for k, v in project.env.items()}
    return [arg for k, v in env.items() for arg in ("-e", f"{k}={v}")]


def _name(project: Project) -> str:
    return f"mao-qa-{project.id}-{uuid.uuid4().hex[:12]}"


def pull(project: Project) -> None:
    """Pull the project's image unless it is already on this machine."""
    if _docker("image", "inspect", project.image).returncode == 0:
        return
    try:
        done = _docker("pull", "--quiet", project.image, timeout=LIMITS["install-timeout"])
    except subprocess.TimeoutExpired as exc:
        raise ProjectError(f"{project.id}: pulling {project.image} did not finish in {exc.timeout} s") from exc
    if done.returncode != 0:
        raise ProjectError(f"{project.id}: could not pull image {project.image}\n" + _tail(done.stderr))


@contextmanager
def installed(project: Project, source: Path) -> Iterator[Installation]:
    """Run the install command in a container of the project's image, keep the result as a local image,
    and remove that image at the end."""
    pull(project)
    container, image = _name(project), f"mao-qa/{project.id}:{uuid.uuid4().hex[:12]}"
    try:
        created = _docker("run", "-d", "--name", container, "--init", "--tmpfs", CONTAINER_TMP,
                          "-v", f"{source}:{CONTAINER_SOURCE}", "-w", CONTAINER_SOURCE,
                          project.image, "sleep", "infinity")
        if created.returncode != 0:
            raise ProjectError(f"{project.id}: could not start a container of {project.image}\n"
                               + _tail(created.stderr))
        try:
            done = _docker("exec", *_env_args(project), container, "sh", "-c", project.install,
                           timeout=LIMITS["install-timeout"])
        except subprocess.TimeoutExpired as exc:
            raise ProjectError(f"{project.id}: install did not finish in {exc.timeout} s: {project.install}") from exc
        if done.returncode != 0:
            raise ProjectError(f"{project.id}: install failed with exit code {done.returncode}: {project.install}\n"
                               + _tail(done.stdout + done.stderr))
        committed = _docker("commit", container, image)
        if committed.returncode != 0:
            raise ProjectError(f"{project.id}: could not keep the installed image\n" + _tail(committed.stderr))
    finally:
        _docker("rm", "-f", container)
    try:
        yield Installation(image, source)
    finally:
        _docker("rmi", "-f", image)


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


@contextmanager
def start(project: Project, installation: Installation, workdir: Path,
          ready_timeout: float = LIMITS["ready-timeout"]) -> Iterator[RunningProject]:
    """Start the installed project in a new container with its run variables and an empty {tmp},
    wait until it is ready, and stop and remove the container at the end.

    `project` may differ from the installed one in port, env and run (another instance of the same install).
    """
    tmp = workdir / "tmp"
    tmp.mkdir(parents=True)
    container, log = _name(project), workdir / "server.log"
    with log.open("wb") as out:
        process = subprocess.Popen(
            ["docker", "run", "--name", container, "--init", "-p", f"127.0.0.1:{project.port}:{project.port}",
             "-v", f"{installation.source}:{CONTAINER_SOURCE}", "-v", f"{tmp.resolve()}:{CONTAINER_TMP}",
             "-w", CONTAINER_SOURCE, *_env_args(project), installation.image, "sh", "-c", project.run],
            stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    base_url = f"http://127.0.0.1:{project.port}"
    try:
        wait_ready(base_url + project.ready_path, process, ready_timeout, log)
        yield RunningProject(project, base_url, container, installation, log)
    finally:
        _docker("stop", "-t", str(STOP_SECONDS), container, timeout=STOP_SECONDS + 30)
        _docker("rm", "-f", container)
        process.wait()


@contextmanager
def run_project(project: Project, source: Path, workdir: Path,
                ready_timeout: float = LIMITS["ready-timeout"]) -> Iterator[RunningProject]:
    """Install the project, start it, wait until it is ready, and remove its containers and image at the end."""
    with installed(project, source) as installation, start(project, installation, workdir, ready_timeout) as running:
        yield running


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
