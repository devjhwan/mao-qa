"""Settings and fixtures common to every project.

Each projects/<id>/conftest.py defines `running_project` (lib.server.project_fixture);
the fixtures here build on it.
"""

import pytest
from hypothesis import HealthCheck, settings

from lib import LIMITS, result
from lib.client import auth_headers, client as make_client
from lib.openapi import openapi_schema  # noqa: F401  (fixture for lib.openapi.test_api_schema)
from lib.server import ProjectError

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


# qa-result.json for the MAO server (lib/result.py; qa.yml passes these options).
_SETUP_ERROR = pytest.StashKey[str]()


def pytest_addoption(parser):
    parser.addoption("--qa-result", metavar="PATH", help="write qa-result.json to PATH when the run ends")
    parser.addoption("--qa-project", default="", help="project id for --qa-result")
    parser.addoption("--qa-sha", default="", help="tested commit for --qa-result")


def pytest_runtest_makereport(item, call):
    if call.excinfo is not None and call.excinfo.errisinstance(ProjectError):
        item.config.stash.setdefault(_SETUP_ERROR, str(call.excinfo.value))


def pytest_sessionfinish(session):
    config = session.config
    path = config.getoption("--qa-result")
    if not path:
        return
    reporter = config.pluginmanager.get_plugin("terminalreporter")
    counts, failures = result.counts_and_failures(reporter.stats if reporter else {})
    result.write(path, result.build(config.getoption("--qa-project"), config.getoption("--qa-sha"), counts,
                                    failures, config.stash.get(_SETUP_ERROR, None)))
