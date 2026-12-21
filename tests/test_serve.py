import json
import sys

from lib.result import part, read
from lib.serve import main
from tests.test_server import APP, IMAGE, docker_names, free_port, write_toml

# Runs as the command: writes what it got from lib.serve and what the started project answered.
PROBE = """
import json, os, sys, httpx
url = os.environ["QA_BASE_URL"]
json.dump({"project": os.environ["QA_PROJECT"], "url": url, "ready": httpx.get(url + "/ready").status_code,
           "container": os.environ["QA_CONTAINER"].startswith("mao-qa-fake-"),
           "modes": {name: httpx.get(value + "/env").json()["env"]["APP_MODE"]
                     for name, value in os.environ.items() if name.startswith("QA_BASE_URL")}}, open(sys.argv[1], "w"))
sys.exit(3)
"""


def test_runs_the_command_against_the_started_project_and_its_instances(tmp_path, monkeypatch):
    port = free_port()
    project_dir = write_toml(tmp_path / "fake", f"""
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
    source = tmp_path / "src"
    source.mkdir()
    (source / "app.py").write_text(APP)
    monkeypatch.setenv("QA_PROJECT_SOURCE", str(source))
    seen = tmp_path / "seen.json"
    assert main([str(project_dir), "--", sys.executable, "-c", PROBE, str(seen)]) == 3
    assert json.loads(seen.read_text()) == {"project": "fake", "url": f"http://127.0.0.1:{port}", "ready": 200,
                                               "container": True,
                                               "modes": {"QA_BASE_URL": "normal", "QA_BASE_URL_DEMO": "demo"}}
    assert docker_names("containers") == [] and docker_names("images") == []


def test_writes_a_setup_error_when_the_project_cannot_start(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("QA_PROJECT_SOURCE", raising=False)
    out = tmp_path / "parts" / "playwright.json"
    assert main(["projects/mao-server", "--setup-error-out", str(out), "--", "true"]) == 1
    error = read(out)["setup_error"]
    assert "QA_PROJECT_SOURCE" in error and error in capsys.readouterr().err
    assert read(out) == part({}, [], error)
