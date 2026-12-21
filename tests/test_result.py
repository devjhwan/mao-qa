import json
import tempfile
import unittest
from pathlib import Path

from lib.result import MESSAGE_LIMIT, part, write


class PartTest(unittest.TestCase):
    def test_passes_when_nothing_failed_or_errored(self):
        self.assertEqual(part({"passed": 3, "skipped": 1}, [], None), {
            "passed": True, "counts": {"passed": 3, "failed": 0, "errors": 0, "skipped": 1}, "failures": [],
            "setup_error": None})

    def test_fails_on_a_failure_or_an_error(self):
        self.assertFalse(part({"passed": 3, "failed": 1}, [("t", "m")], None)["passed"])
        self.assertFalse(part({"passed": 3, "errors": 1}, [("t", "m")], None)["passed"])

    def test_cuts_failure_messages(self):
        self.assertEqual(part({"failed": 1}, [("t", "x" * 5000)], None)["failures"],
                         [{"test": "t", "message": "x" * MESSAGE_LIMIT}])

    def test_setup_error_clears_counts_and_failures(self):
        self.assertEqual(part({"errors": 2}, [("t", "m")], "install failed"), {
            "passed": False, "counts": {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}, "failures": [],
            "setup_error": "install failed"})

    def test_write_creates_the_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "parts" / "part.json"
            write(out, part({"passed": 1}, [], None))
            self.assertEqual(json.loads(out.read_text()), part({"passed": 1}, [], None))
