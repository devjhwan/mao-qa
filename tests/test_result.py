import json
import textwrap

from lib.result import MESSAGE_LIMIT, build, counts_and_failures, main, merge, part, write


class Report:
    def __init__(self, nodeid, text=""):
        self.nodeid, self.longreprtext = nodeid, text


def test_build_passes_when_nothing_failed_or_errored():
    result = build("p", "abc", {"passed": 3, "skipped": 1}, [], None)
    assert result == {"project": "p", "sha": "abc", "passed": True,
                      "counts": {"passed": 3, "failed": 0, "errors": 0, "skipped": 1},
                      "failures": [], "setup_error": None}


def test_build_fails_on_a_failure_or_an_error():
    assert not build("p", "abc", {"passed": 3, "failed": 1}, [("t", "m")], None)["passed"]
    assert not build("p", "abc", {"passed": 3, "errors": 1}, [("t", "m")], None)["passed"]


def test_build_cuts_failure_messages():
    result = build("p", "abc", {"failed": 1}, [("projects/p/test_x.py::test_a", "x" * 5000)], None)
    assert result["failures"] == [{"test": "projects/p/test_x.py::test_a", "message": "x" * MESSAGE_LIMIT}]


def test_setup_error_clears_counts_and_failures():
    result = build("p", "abc", {"errors": 2}, [("t", "m")], "install failed")
    assert result["passed"] is False
    assert result["counts"] == {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    assert result["failures"] == [] and result["setup_error"] == "install failed"


def test_counts_and_failures_from_terminal_stats():
    stats = {"passed": [Report("a")] * 2, "failed": [Report("f", "boom")], "error": [Report("e", "bad")],
             "skipped": [Report("s")], "warnings": [object()]}
    counts, failures = counts_and_failures(stats)
    assert counts == {"passed": 2, "failed": 1, "errors": 1, "skipped": 1}
    assert failures == [("f", "boom"), ("e", "bad")]


def test_write_and_fallback_command(tmp_path):
    out = tmp_path / "qa-result.json"
    main(["--out", str(out), "--project", "p", "--sha", "abc", "--setup-error", "could not check out"])
    assert json.loads(out.read_text()) == build("p", "abc", {}, [], "could not check out")
    write(out, build("p", "abc", {}, [], None))
    assert json.loads(out.read_text())["passed"] is True


PYTEST = part({"passed": 3, "failed": 1}, [("projects/p/test_a.py::test_x", "boom")], None)
PLAYWRIGHT = part({"passed": 4, "skipped": 2}, [], None)


def test_merge_sums_counts_and_concatenates_failures():
    failed = part({"passed": 1, "errors": 1}, [("projects/p/a.spec.ts › phone › t", "bad")], None)
    result = merge("p", "abc", {"pytest": PYTEST, "playwright": failed})
    assert result == {"project": "p", "sha": "abc", "passed": False,
                      "counts": {"passed": 4, "failed": 1, "errors": 1, "skipped": 0},
                      "failures": [{"test": "projects/p/test_a.py::test_x", "message": "boom"},
                                   {"test": "projects/p/a.spec.ts › phone › t", "message": "bad"}],
                      "setup_error": None}


def test_merge_passes_only_if_every_part_passed():
    assert merge("p", "abc", {"playwright": PLAYWRIGHT})["passed"] is True
    assert merge("p", "abc", {"pytest": part({"passed": 1}, [], None), "playwright": PLAYWRIGHT})["passed"] is True
    # A part can fail without a counted failure (for example Playwright timed out the whole run).
    timed_out = {**PLAYWRIGHT, "passed": False}
    assert merge("p", "abc", {"pytest": part({"passed": 1}, [], None), "playwright": timed_out})["passed"] is False


def test_merge_reports_setup_errors_and_missing_parts():
    result = merge("p", "abc", {"pytest": part({}, [], "install failed"), "playwright": None})
    assert result == build("p", "abc", {}, [], "install failed\nplaywright stopped before it wrote its result")


def test_merge_command_reads_parts(tmp_path):
    write(tmp_path / "pytest.json", build("p", "abc", {"passed": 3, "failed": 1},
                                          [("projects/p/test_a.py::test_x", "boom")], None))
    (tmp_path / "playwright.json").write_text("not json")
    out = tmp_path / "qa-result.json"
    main(["--out", str(out), "--project", "p", "--sha", "abc", "--part", f"pytest={tmp_path / 'pytest.json'}",
          "--part", f"playwright={tmp_path / 'playwright.json'}"])
    assert json.loads(out.read_text()) == merge("p", "abc", {"pytest": PYTEST, "playwright": None})


def run_with_result(pytester, test_body):
    """A nested pytest run with the root conftest's --qa-result hooks."""
    root = __import__("pathlib").Path(__file__).resolve().parents[1]
    pytester.makeconftest((root / "conftest.py").read_text())
    pytester.makepyfile(test_it=textwrap.dedent(test_body))
    out = pytester.path / "qa-result.json"
    pytester.runpytest_inprocess("-p", "no:cacheprovider", "--qa-result", str(out), "--qa-project", "p",
                                 "--qa-sha", "abc")
    return json.loads(out.read_text())


def test_pytest_writes_counts_and_failures(pytester):
    result = run_with_result(pytester, """
        import pytest

        def test_ok(): pass
        def test_bad(): assert 1 == 2, "one is not two"
        @pytest.mark.skip
        def test_skipped(): pass
    """)
    assert result["counts"] == {"passed": 1, "failed": 1, "errors": 0, "skipped": 1}
    assert result["passed"] is False and result["setup_error"] is None
    assert [f["test"] for f in result["failures"]] == ["test_it.py::test_bad"]
    assert "one is not two" in result["failures"][0]["message"]


def test_pytest_reports_a_project_that_cannot_start_as_setup_error(pytester):
    result = run_with_result(pytester, """
        import pytest
        from lib.server import ProjectError

        @pytest.fixture
        def running_project():
            raise ProjectError("the project exited with code 1")

        def test_a(running_project): pass
        def test_b(running_project): pass
    """)
    assert result == build("p", "abc", {}, [], "the project exited with code 1")
