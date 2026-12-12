"""Fixtures of this project. `running_project` installs and starts it from project.toml."""

from pathlib import Path

from lib.server import load_project, project_fixture

running_project = project_fixture(load_project(Path(__file__).parent))
