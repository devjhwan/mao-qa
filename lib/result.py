"""qa-result.json: the outcome of one QA run, read by the MAO server.

`pytest --qa-result PATH` writes it when the run ends (conftest.py). When the run stopped before
pytest could, qa.yml calls `python -m lib.result --out PATH --project ID --sha SHA --setup-error REASON`.
Standard library only, so that fallback works even when the QA dependencies did not install.
"""

import argparse
import json
from pathlib import Path

MESSAGE_LIMIT = 2000
OUTCOMES = ("passed", "failed", "errors", "skipped")


def build(project: str, sha: str, counts: dict[str, int], failures: list[tuple[str, str]],
          setup_error: str | None) -> dict:
    """The qa-result.json document. A setup error replaces every count and failure."""
    if setup_error is not None:
        counts, failures = {}, []
    counts = {k: counts.get(k, 0) for k in OUTCOMES}
    return {
        "project": project,
        "sha": sha,
        "passed": setup_error is None and counts["failed"] == 0 and counts["errors"] == 0,
        "counts": counts,
        "failures": [{"test": test, "message": message[:MESSAGE_LIMIT]} for test, message in failures],
        "setup_error": setup_error,
    }


def write(path: str | Path, result: dict) -> None:
    Path(path).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def counts_and_failures(stats: dict[str, list]) -> tuple[dict[str, int], list[tuple[str, str]]]:
    """Counts and failures from the terminal reporter's stats, as pytest's own summary counts them."""
    counts = {"passed": len(stats.get("passed", [])), "failed": len(stats.get("failed", [])),
              "errors": len(stats.get("error", [])), "skipped": len(stats.get("skipped", []))}
    failures = [(r.nodeid, r.longreprtext) for key in ("failed", "error") for r in stats.get(key, [])]
    return counts, failures


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Write qa-result.json for a run that stopped before pytest wrote it")
    parser.add_argument("--out", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--setup-error", required=True)
    args = parser.parse_args(argv)
    write(args.out, build(args.project, args.sha, {}, [], args.setup_error))


if __name__ == "__main__":
    main()
