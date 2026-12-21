"""A Schemathesis sweep over every operation of the running project's OpenAPI document.

A project's test_api_schema.py imports `test_api_schema`; the root conftest.py provides
`openapi_schema`. For now the sweep fails only on a server error (5xx) answer.
"""

import json

import pytest
import requests
import schemathesis
from hypothesis import settings
from schemathesis.checks import not_a_server_error
from schemathesis.config import SchemathesisConfig

from lib import LIMITS
from lib.client import auth_headers, client
from lib.server import ProjectError, RunningProject

# Only the fuzzing phase, so max_examples bounds the requests per operation. Valid and invalid
# data; the same commit always gets the same requests, so a verdict can be reproduced.
CONFIG = SchemathesisConfig.from_dict({
    "phases": {"examples": {"enabled": False}, "coverage": {"enabled": False}, "stateful": {"enabled": False}},
    "generation": {"mode": "all", "deterministic": True, "database": "none"},
})


def openapi_document(running: RunningProject) -> dict:
    """The OpenAPI document served at openapi_path, or printed by openapi_command when the project serves none."""
    project = running.project
    if project.openapi_path is None and project.openapi_command is None:
        raise ProjectError(f"{project.id} has no OpenAPI document: project.toml sets neither openapi_path nor openapi_command")
    if project.openapi_path is not None:
        with client(running.base_url, auth_headers(project)) as http:
            r = http.get(project.openapi_path)
        if r.status_code != 200:
            raise ProjectError(f"{project.openapi_path} answered {r.status_code}")
        return r.json()
    done = running.run(project.openapi_command)
    if done.returncode != 0:
        raise ProjectError(f"openapi_command failed with exit code {done.returncode}\n{done.stderr[-2000:]}")
    return json.loads(done.stdout)


@pytest.fixture
def openapi_schema(running_project):
    return schemathesis.openapi.from_dict(openapi_document(running_project), config=CONFIG)


schema = schemathesis.pytest.from_fixture("openapi_schema")


@schema.parametrize()
@settings(max_examples=LIMITS["schemathesis-max-examples"])
def test_api_schema(case, running_project):
    session = requests.Session()
    session.trust_env = False  # the project runs on this machine
    case.call_and_validate(base_url=running_project.base_url, session=session,
                           headers=auth_headers(running_project.project), checks=[not_a_server_error])
