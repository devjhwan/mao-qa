"""Settings and fixtures common to every project.

Each projects/<id>/conftest.py defines `running_project` (lib.server.project_fixture);
the fixtures here build on it.
"""

import pytest
from hypothesis import HealthCheck, settings

from lib import LIMITS
from lib.client import auth_headers, client as make_client
from lib.openapi import openapi_schema  # noqa: F401  (fixture for lib.openapi.test_api_schema)

# The default profile. The same commit always gets the same examples, so a verdict can be
# reproduced. Requests go to a real server: no deadline, and slow data is expected.
settings.register_profile("mao-qa", max_examples=LIMITS["hypothesis-max-examples"], derandomize=True,
                          database=None, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.load_profile("mao-qa")


@pytest.fixture
def project(running_project):
    return running_project.project


@pytest.fixture
def server(running_project) -> str:
    """The base URL of the running project."""
    return running_project.base_url


@pytest.fixture
def client(running_project):
    """An httpx client for the project, sending its auth header."""
    with make_client(running_project.base_url, auth_headers(running_project.project)) as http:
        yield http


@pytest.fixture
def anonymous_client(running_project):
    """An httpx client for the project without any auth header."""
    with make_client(running_project.base_url) as http:
        yield http
