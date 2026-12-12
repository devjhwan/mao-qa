import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from lib.server import Project, ProjectError, load_project, run_project, source_dir, stop, wait_ready

ROOT = Path(__file__).resolve().parents[1]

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

    HTTPServer(("127.0.0.1", int(os.environ["APP_PORT"])), H).serve_forever()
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
    fields = dict(id="fake", repo="o/fake", install="python -c 'open(\"installed\", \"w\").write(\"yes\")'",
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


def test_load_project_reads_fields_and_auth_headers(tmp_path):
    directory = write_toml(tmp_path / "demo", """
        repo = "o/demo"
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
    assert project == Project(id="demo", repo="o/demo", install="pip install .", run="python -m demo", port=9000,
                              ready_path="/health", openapi_path="/openapi.json", env={"TOKEN": "t"},
                              auth_headers={"Authorization": "Bearer t"})


@pytest.mark.parametrize("openapi", ["", 'openapi_path = "/a"\nopenapi_command = "b"'])
def test_load_project_needs_exactly_one_openapi_source(tmp_path, openapi):
    directory = write_toml(tmp_path / "demo", f"""
        repo = "o/demo"
        install = "true"
        run = "true"
        port = 9000
        ready_path = "/health"
    """ + openapi)
    with pytest.raises(ProjectError, match="exactly one"):
        load_project(directory)


def test_source_dir_needs_an_existing_directory(monkeypatch, tmp_path):
    monkeypatch.delenv("QA_PROJECT_SOURCE", raising=False)
    with pytest.raises(ProjectError, match="QA_PROJECT_SOURCE"):
        source_dir()
    monkeypatch.setenv("QA_PROJECT_SOURCE", str(tmp_path))
    assert source_dir() == tmp_path.resolve()


def test_run_project_installs_in_own_venv_starts_and_stops(source, tmp_path, monkeypatch):
    import httpx

    monkeypatch.setenv("QA_ONLY_SECRET", "must not reach the project")
    project = make_project()
    with run_project(project, source, tmp_path / "work") as running:
        env = httpx.get(running.base_url + "/env", trust_env=False).json()["env"]
        prefix = running.run("python -c 'import sys; print(sys.prefix)'").stdout.strip()
    assert running.base_url == f"http://127.0.0.1:{project.port}"
    assert (source / "installed").read_text() == "yes"
    assert prefix == str(tmp_path / "work" / "venv")
    assert env["VIRTUAL_ENV"] == str(tmp_path / "work" / "venv")
    assert env["APP_DATA"] == str(tmp_path / "work" / "tmp" / "data.db")
    assert "QA_ONLY_SECRET" not in env
    with pytest.raises(httpx.ConnectError):
        httpx.get(running.base_url + "/ready", trust_env=False)


def test_failed_install_is_reported(source, tmp_path):
    project = make_project(install="python -c 'import sys; print(\"boom\"); sys.exit(3)'")
    with pytest.raises(ProjectError, match=r"install failed with exit code 3(.|\n)*boom"):
        with run_project(project, source, tmp_path / "work"):
            pass


def test_project_that_exits_is_reported(source, tmp_path):
    project = make_project(run="python -c 'print(\"crashed\"); raise SystemExit(2)'")
    with pytest.raises(ProjectError, match=r"exited with code 2(.|\n)*crashed"):
        with run_project(project, source, tmp_path / "work"):
            pass


def test_wait_ready_gives_up_after_the_timeout(tmp_path):
    log = tmp_path / "log"
    log.write_text("still starting")
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    try:
        with pytest.raises(ProjectError, match=r"did not answer 2xx within 0.5 s(.|\n)*still starting"):
            wait_ready(f"http://127.0.0.1:{free_port()}/ready", process, 0.5, log)
    finally:
        stop(process)
    assert process.returncode is not None


def test_stop_ends_child_processes(tmp_path):
    pid_file = tmp_path / "child"
    script = ("import subprocess, sys, time; "
              "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
              f"open({str(pid_file)!r}, 'w').write(str(p.pid)); time.sleep(60)")
    process = subprocess.Popen([sys.executable, "-c", script], start_new_session=True)
    try:
        for _ in range(100):
            if pid_file.exists() and pid_file.read_text():
                break
            time.sleep(0.05)
        child = int(pid_file.read_text())
    finally:
        stop(process)
    for _ in range(50):
        if not alive(child):
            return
        time.sleep(0.1)
    raise AssertionError("the child process still runs")


def alive(pid: int) -> bool:
    """Running and not a zombie (a container's init may not reap it at once)."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(") ")[1][0] != "Z"
    except FileNotFoundError:
        return False
