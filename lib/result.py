"""The qa-result part that lib/serve.py and lib/sweep.py write: the outcome of one kind of test.

shared/result.ts describes the format and merges the parts into qa-result.json.
"""

import json
from pathlib import Path

MESSAGE_LIMIT = 2000
OUTCOMES = ("passed", "failed", "errors", "skipped")


def part(counts: dict[str, int], failures: list[tuple[str, str]], setup_error: str | None) -> dict:
    """The result of one kind of test. A setup error replaces every count and failure."""
    if setup_error is not None:
        counts, failures = {}, []
    counts = {k: counts.get(k, 0) for k in OUTCOMES}
    return {
        "passed": setup_error is None and counts["failed"] == 0 and counts["errors"] == 0,
        "counts": counts,
        "failures": [{"test": test, "message": message[:MESSAGE_LIMIT]} for test, message in failures],
        "setup_error": setup_error,
    }


def write(path: str | Path, result: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
