import contextlib
import io
import json
import os
import sys
from unittest import mock

from lib.result import part
from lib.serve import main
from tests.test_server import APP, IMAGE, TempDirTestCase, docker_names, free_port, write_toml

# Runs as the command: writes what it got from lib.serve and what the started project answered.
PROBE = """
import json, os, sys
from lib.server import get
url = os.environ["QA_BASE_URL"]
json.dump({"project": os.environ["QA_PROJECT"], "url": url, "ready": get(url + "/ready")[0],
           "container": os.environ["QA_CONTAINER"].startswith("mao-qa-fake-"),
           "modes": {name: json.loads(get(value + "/env")[1])["env"]["APP_MODE"]
                     for name, value in os.environ.items() if name.startswith("QA_BASE_URL")}}, open(sys.argv[1], "w"))
sys.exit(3)
"""


class ServeTest(TempDirTestCase):
    def test_runs_the_command_against_the_started_project_and_its_instances(self):
        port = free_port()
        project_dir = write_toml(self.tmp / "fake", f"""
            repo = "o/fake"
            image = "{IMAGE}"
            install = "true"
            run = "python app.py"
            port = {port}
            ready_path = "/ready"
            openapi_path = "/openapi.json"
            [env]
            APP_PORT = "{{port}}"
            APP_MODE = "normal"
            [instances.demo]
            port = {free_port()}
            [instances.demo.env]
            APP_MODE = "demo"
        """)
        source = self.tmp / "src"
        source.mkdir()
        (source / "app.py").write_text(APP)
        seen = self.tmp / "seen.json"
        with mock.patch.dict(os.environ, {"QA_PROJECT_SOURCE": str(source)}):
            self.assertEqual(main([str(project_dir), "--", sys.executable, "-c", PROBE, str(seen)]), 3)
        self.assertEqual(json.loads(seen.read_text()), {
            "project": "fake", "url": f"http://127.0.0.1:{port}", "ready": 200, "container": True,
            "modes": {"QA_BASE_URL": "normal", "QA_BASE_URL_DEMO": "demo"}})
        self.assertEqual(docker_names("containers"), [])
        self.assertEqual(docker_names("images"), [])

    def test_writes_a_setup_error_when_the_project_cannot_start(self):
        out = self.tmp / "parts" / "playwright.json"
        with mock.patch.dict(os.environ), contextlib.redirect_stderr(io.StringIO()) as stderr:
            os.environ.pop("QA_PROJECT_SOURCE", None)
            self.assertEqual(main(["projects/mao-server", "--setup-error-out", str(out), "--", "true"]), 1)
        written = json.loads(out.read_text())
        self.assertIn("QA_PROJECT_SOURCE", written["setup_error"])
        self.assertIn(written["setup_error"], stderr.getvalue())
        self.assertEqual(written, part({}, [], written["setup_error"]))
