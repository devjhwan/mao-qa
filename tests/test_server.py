import json
import os
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from lib.server import (CONTAINER_TMP, Project, ProjectError, get, load_project, run_project, source_dir, start,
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


class TempDirTestCase(unittest.TestCase):
    """Gives every test an empty directory, self.tmp."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)


def serve_http(test: unittest.TestCase, status: int, document: dict) -> tuple[str, list]:
    """Start a local HTTP server that answers every GET with `document` until the test ends: its URL and the
    requests seen, as (path, headers)."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(document).encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}", seen


def docker_names(kind: str) -> list[str]:
    """The names of mao-qa's containers, or the tags of its images, on this machine."""
    if kind == "containers":
        args = ["ps", "-a", "--filter", "name=mao-qa-fake-", "--format", "{{.Names}}"]
    else:
        args = ["images", "mao-qa/fake", "--format", "{{.Tag}}"]
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=True).stdout.split()


def in_container(container: str, command: str) -> str:
    """The output of a shell command run in a container."""
    return subprocess.run(["docker", "exec", container, "sh", "-c", command],
                          capture_output=True, text=True, check=True).stdout


MINIMAL_TOML = textwrap.dedent("""
    repo = "o/demo"
    image = "python:3.13-slim"
    install = "true"
    run = "true"
    port = 9000
    ready_path = "/health"
""")


class LoadProjectTest(TempDirTestCase):
    def test_every_project_toml_loads(self):
        for project_dir in sorted((ROOT / "projects").iterdir()):
            with self.subTest(project_dir.name):
                project = load_project(project_dir)
                self.assertEqual(project.id, project_dir.name)
                self.assertEqual(project.repo.count("/"), 1)
                self.assertTrue(project.ready_path.startswith("/"))
                self.assertRegex(project.image, r"^[a-z0-9./-]+:[\w.-]+$")  # an image with a tag

    def test_reads_fields_and_auth_headers(self):
        directory = write_toml(self.tmp / "demo", """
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
        self.assertEqual(load_project(directory), Project(
            id="demo", repo="o/demo", image=IMAGE, install="pip install .", run="python -m demo", port=9000,
            ready_path="/health", openapi_path="/openapi.json", env={"TOKEN": "t"},
            auth_headers={"Authorization": "Bearer t"}))

    def test_allows_no_openapi_source(self):
        project = load_project(write_toml(self.tmp / "demo", MINIMAL_TOML))
        self.assertIsNone(project.openapi_path)
        self.assertIsNone(project.openapi_command)

    def test_refuses_both_openapi_sources(self):
        directory = write_toml(self.tmp / "demo", MINIMAL_TOML + 'openapi_path = "/a"\nopenapi_command = "b"')
        with self.assertRaisesRegex(ProjectError, "at most one"):
            load_project(directory)

    def test_reads_extra_instances(self):
        project = load_project(write_toml(self.tmp / "demo", MINIMAL_TOML + textwrap.dedent("""
            [env]
            TOKEN = "t"
            MODE = "normal"
            [instances.demo]
            port = 9001
            [instances.demo.env]
            MODE = "demo"
            [instances.plain]
            port = 9002
        """)))
        base = replace(project, instances={})
        self.assertEqual((base.port, base.env), (9000, {"TOKEN": "t", "MODE": "normal"}))
        self.assertEqual(project.instances, {"demo": replace(base, port=9001, env={"TOKEN": "t", "MODE": "demo"}),
                                             "plain": replace(base, port=9002)})

    def test_refuses_a_wrong_instance(self):
        for i, (instance, message) in enumerate([
            ("[instances.my-demo]\nport = 9001", "instance name 'my-demo'"),
            ("[instances.demo.env]\nMODE = 'demo'", "takes port"),
            ("[instances.demo]\nport = 9001\nrun = 'other'", "takes port"),
        ]):
            with self.subTest(instance), self.assertRaisesRegex(ProjectError, message):
                load_project(write_toml(self.tmp / str(i), MINIMAL_TOML + instance))


class SourceDirTest(TempDirTestCase):
    def test_needs_an_existing_directory(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("QA_PROJECT_SOURCE", None)
            with self.assertRaisesRegex(ProjectError, "QA_PROJECT_SOURCE"):
                source_dir()
            os.environ["QA_PROJECT_SOURCE"] = str(self.tmp)
            self.assertEqual(source_dir(), self.tmp.resolve())


class GetTest(unittest.TestCase):
    @mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9"})
    def test_sends_the_path_and_headers_without_a_proxy(self):
        url, seen = serve_http(self, 404, {"a": 1})
        self.assertEqual(get(url + "/x?y=1", {"Authorization": "Bearer t"}), (404, b'{"a": 1}'))
        path, headers = seen[0]
        self.assertEqual((path, headers["Authorization"]), ("/x?y=1", "Bearer t"))


class RunProjectTest(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.source = self.tmp / "src"
        self.source.mkdir()
        (self.source / "app.py").write_text(APP)

    def assert_nothing_left(self):
        self.assertEqual(docker_names("containers"), [])
        self.assertEqual(docker_names("images"), [])

    def assert_not_started(self, project: Project, message: str):
        with self.assertRaisesRegex(ProjectError, message):
            with run_project(project, self.source, self.tmp / "work"):
                pass
        self.assert_nothing_left()

    @mock.patch.dict(os.environ, {"QA_ONLY_SECRET": "must not reach the project", "LANG": "C.UTF-8"})
    def test_installs_once_and_runs_in_a_container(self):
        project = make_project()
        with run_project(project, self.source, self.tmp / "work") as running:
            env = json.loads(get(running.base_url + "/env")[1])["env"]
            installed = in_container(running.container, "cat /installed").strip()
            tmp_files = in_container(running.container, f"ls -A {CONTAINER_TMP}")
            self.assertEqual(docker_names("containers"), [running.container])
            self.assertEqual(len(docker_names("images")), 1)
        self.assertEqual(running.base_url, f"http://127.0.0.1:{project.port}")
        self.assertEqual((self.source / "installed").read_text(), "yes\n")
        self.assertEqual(installed, f"{CONTAINER_TMP}/data.db")
        self.assertEqual(tmp_files, "")
        self.assertEqual(env["APP_DATA"], f"{CONTAINER_TMP}/data.db")
        self.assertEqual(env["LANG"], "C.UTF-8")
        self.assertNotIn("QA_ONLY_SECRET", env)
        with self.assertRaises(ConnectionRefusedError):
            get(running.base_url + "/ready")
        self.assert_nothing_left()

    def test_another_instance_runs_from_the_same_install(self):
        project = make_project()
        with run_project(project, self.source, self.tmp / "work") as running:
            (self.source / "installed").unlink()
            other = replace(project, port=free_port(), env=project.env | {"APP_EXTRA": "1"})
            with start(other, running.installation, self.tmp / "other") as instance:
                env = json.loads(get(instance.base_url + "/env")[1])["env"]
                self.assertEqual(in_container(instance.container, "cat /installed").strip(),
                                 f"{CONTAINER_TMP}/data.db")
                self.assertNotEqual(instance.container, running.container)
            self.assertEqual(get(running.base_url + "/ready")[0], 200)
        self.assertEqual((env["APP_EXTRA"], env["APP_PORT"]), ("1", str(other.port)))
        self.assertFalse((self.source / "installed").exists())  # not installed again
        self.assert_nothing_left()

    def test_unpullable_image_is_reported(self):
        self.assert_not_started(make_project(image="127.0.0.1:9/mao-qa-missing:none"),
                                "could not pull image 127.0.0.1:9/mao-qa-missing:none")

    def test_failed_install_is_reported(self):
        self.assert_not_started(make_project(install="python -c 'import sys; print(\"boom\"); sys.exit(3)'"),
                                r"install failed with exit code 3(.|\n)*boom")

    def test_project_that_exits_is_reported(self):
        self.assert_not_started(make_project(run="python -c 'print(\"crashed\"); raise SystemExit(2)'"),
                                r"exited with code 2(.|\n)*crashed")


class WaitReadyTest(TempDirTestCase):
    def test_gives_up_after_the_timeout(self):
        log = self.tmp / "log"
        log.write_text("still starting")
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            with self.assertRaisesRegex(ProjectError, r"did not answer 2xx within 0.5 s(.|\n)*still starting"):
                wait_ready(f"http://127.0.0.1:{free_port()}/ready", process, 0.5, log)
        finally:
            process.kill()
            process.wait()
