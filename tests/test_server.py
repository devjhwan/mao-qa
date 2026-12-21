import re
import socket
import subprocess
import sys
import textwrap
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from lib.server import (CONTAINER_TMP, Project, ProjectError, load_project, run_project, source_dir, start,
                        wait_ready)

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "python:3.13-slim"

# A stand-in project: answers 200 on /ready and reports its environment on /env.
APP = textwrap.dedent("""
    import json, os
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({"env": dict(os.environ)}).encode()
            self.send_response(200 if self.path in ("/ready", "/env") else 404)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    HTTPServer(("0.0.0.0", int(os.environ["APP_PORT"])), H).serve_forever()
""")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def write_toml(directory: Path, text: str) -> Path:
    directory.mkdir(parents=True)
    (directory / "project.toml").write_text(textwrap.dedent(text))
    return directory


def make_project(**overrides) -> Project:
    # The install writes into the checkout and, outside it, into the image (with an [env] value).
    fields = dict(id="fake", repo="o/fake", image=IMAGE,
                  install="echo yes > installed && echo \"$APP_DATA\" > /installed",
                  run="python app.py", port=free_port(), ready_path="/ready", openapi_path="/openapi.json",
                  env={"APP_PORT": "{port}", "APP_DATA": "{tmp}/data.db"})
    return Project(**fields | overrides)


@pytest.fixture
def source(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text(APP)
    return src


@pytest.mark.parametrize("project_dir", sorted((ROOT / "projects").iterdir()))
def test_every_project_toml_loads(project_dir):
    project = load_project(project_dir)
    assert project.id == project_dir.name
    assert project.repo.count("/") == 1 and project.ready_path.startswith("/")
    assert re.fullmatch(r"[a-z0-9./-]+:[\w.-]+", project.image)  # an image with a tag


def test_load_project_reads_fields_and_auth_headers(tmp_path):
    directory = write_toml(tmp_path / "demo", """
        repo = "o/demo"
        image = "python:3.13-slim"
        install = "pip install ."
        run = "python -m demo"
        port = 9000
        ready_path = "/health"
        openapi_path = "/openapi.json"
        [env]
        TOKEN = "t"
        [auth.headers]
        Authorization = "Bearer t"
    """)
    project = load_project(directory)
    assert project == Project(id="demo", repo="o/demo", image=IMAGE, install="pip install .", run="python -m demo", port=9000,
                              ready_path="/health", openapi_path="/openapi.json", env={"TOKEN": "t"},
                              auth_headers={"Authorization": "Bearer t"})


MINIMAL_TOML = """
    repo = "o/demo"
    image = "python:3.13-slim"
    install = "true"
    run = "true"
    port = 9000
    ready_path = "/health"
"""


def test_load_project_allows_no_openapi_source(tmp_path):
    project = load_project(write_toml(tmp_path / "demo", MINIMAL_TOML))
    assert project.openapi_path is None and project.openapi_command is None


def test_load_project_refuses_both_openapi_sources(tmp_path):
    directory = write_toml(tmp_path / "demo", MINIMAL_TOML + 'openapi_path = "/a"\nopenapi_command = "b"')
    with pytest.raises(ProjectError, match="at most one"):
        load_project(directory)


def test_load_project_reads_extra_instances(tmp_path):
    project = load_project(write_toml(tmp_path / "demo", MINIMAL_TOML + """
    [env]
    TOKEN = "t"
    MODE = "normal"
    [instances.demo]
    port = 9001
    [instances.demo.env]
    MODE = "demo"
    [instances.plain]
    port = 9002
    """))
    base = replace(project, instances={})
    assert (base.port, base.env) == (9000, {"TOKEN": "t", "MODE": "normal"})
    assert project.instances == {"demo": replace(base, port=9001, env={"TOKEN": "t", "MODE": "demo"}),
                                 "plain": replace(base, port=9002)}


@pytest.mark.parametrize("instance, message", [
    ("[instances.my-demo]\nport = 9001", "instance name 'my-demo'"),
    ("[instances.demo.env]\nMODE = 'demo'", "takes port"),
    ("[instances.demo]\nport = 9001\nrun = 'other'", "takes port"),
])
def test_load_project_refuses_a_wrong_instance(tmp_path, instance, message):
    with pytest.raises(ProjectError, match=message):
        load_project(write_toml(tmp_path / "demo", textwrap.dedent(MINIMAL_TOML) + instance))


def test_source_dir_needs_an_existing_directory(monkeypatch, tmp_path):
    monkeypatch.delenv("QA_PROJECT_SOURCE", raising=False)
    with pytest.raises(ProjectError, match="QA_PROJECT_SOURCE"):
        source_dir()
    monkeypatch.setenv("QA_PROJECT_SOURCE", str(tmp_path))
    assert source_dir() == tmp_path.resolve()


def docker_names(kind: str) -> list[str]:
    """The names of mao-qa's containers, or the tags of its images, on this machine."""
    if kind == "containers":
        args = ["ps", "-a", "--filter", "name=mao-qa-fake-", "--format", "{{.Names}}"]
    else:
        args = ["images", "mao-qa/fake", "--format", "{{.Tag}}"]
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=True).stdout.split()


def test_run_project_installs_once_and_runs_in_a_container(source, tmp_path, monkeypatch):
    monkeypatch.setenv("QA_ONLY_SECRET", "must not reach the project")
    monkeypatch.setenv("LANG", "C.UTF-8")
    project = make_project()
    with run_project(project, source, tmp_path / "work") as running:
        env = httpx.get(running.base_url + "/env", trust_env=False).json()["env"]
        installed = running.run("cat /installed").stdout.strip()
        tmp_files = running.run(f"ls -A {CONTAINER_TMP}").stdout
        failed = running.run("echo oops >&2; exit 4")
        assert docker_names("containers") == [running.container]
        assert len(docker_names("images")) == 1
    assert running.base_url == f"http://127.0.0.1:{project.port}"
    assert (source / "installed").read_text() == "yes\n"
    assert installed == f"{CONTAINER_TMP}/data.db"
    assert tmp_files == ""
    assert (failed.returncode, failed.stderr) == (4, "oops\n")
    assert env["APP_DATA"] == f"{CONTAINER_TMP}/data.db" and env["LANG"] == "C.UTF-8"
    assert "QA_ONLY_SECRET" not in env
    with pytest.raises(httpx.ConnectError):
        httpx.get(running.base_url + "/ready", trust_env=False)
    assert docker_names("containers") == [] and docker_names("images") == []


def test_another_instance_runs_from_the_same_install(source, tmp_path):
    project = make_project()
    with run_project(project, source, tmp_path / "work") as running:
        (source / "installed").unlink()
        other = replace(project, port=free_port(), env=project.env | {"APP_EXTRA": "1"})
        with start(other, running.installation, tmp_path / "other") as instance:
            env = httpx.get(instance.base_url + "/env", trust_env=False).json()["env"]
            assert instance.run("cat /installed").stdout.strip() == f"{CONTAINER_TMP}/data.db"
            assert instance.container != running.container
        assert httpx.get(running.base_url + "/ready", trust_env=False).status_code == 200
    assert env["APP_EXTRA"] == "1" and env["APP_PORT"] == str(other.port)
    assert not (source / "installed").exists()  # not installed again
    assert docker_names("containers") == []


def test_unpullable_image_is_reported(source, tmp_path):
    project = make_project(image="127.0.0.1:9/mao-qa-missing:none")
    with pytest.raises(ProjectError, match="could not pull image 127.0.0.1:9/mao-qa-missing:none"):
        with run_project(project, source, tmp_path / "work"):
            pass


def test_failed_install_is_reported(source, tmp_path):
    project = make_project(install="python -c 'import sys; print(\"boom\"); sys.exit(3)'")
    with pytest.raises(ProjectError, match=r"install failed with exit code 3(.|\n)*boom"):
        with run_project(project, source, tmp_path / "work"):
            pass
    assert docker_names("containers") == [] and docker_names("images") == []


def test_project_that_exits_is_reported(source, tmp_path):
    project = make_project(run="python -c 'print(\"crashed\"); raise SystemExit(2)'")
    with pytest.raises(ProjectError, match=r"exited with code 2(.|\n)*crashed"):
        with run_project(project, source, tmp_path / "work"):
            pass
    assert docker_names("containers") == [] and docker_names("images") == []


def test_wait_ready_gives_up_after_the_timeout(tmp_path):
    log = tmp_path / "log"
    log.write_text("still starting")
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        with pytest.raises(ProjectError, match=r"did not answer 2xx within 0.5 s(.|\n)*still starting"):
            wait_ready(f"http://127.0.0.1:{free_port()}/ready", process, 0.5, log)
    finally:
        process.kill()
        process.wait()
