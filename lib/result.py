"""qa-result.json: the outcome of one QA run, read by the MAO server.

A QA run has a part per kind of test: pytest (`pytest --qa-result PATH`, conftest.py), Playwright
(shared/reporter.ts) and the OpenAPI sweep `schemathesis` (lib/sweep.py); lib/serve.py writes the part when the
project cannot start. A part has the qa-result.json keys passed, counts, failures and setup_error. qa.yml merges
the parts with `python -m lib.result --out PATH --project ID --sha SHA --part pytest=PATH --part playwright=PATH ...`.
When the run stopped before any part could be written, it calls `... --setup-error REASON` instead.
Standard library only, so that fallback works even when the QA dependencies did not install.
"""

import argparse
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


def build(project: str, sha: str, counts: dict[str, int], failures: list[tuple[str, str]],
          setup_error: str | None) -> dict:
    """The qa-result.json document."""
    return {"project": project, "sha": sha, **part(counts, failures, setup_error)}


def merge(project: str, sha: str, parts: dict[str, dict | None]) -> dict:
    """One qa-result.json from named parts (None: the part was not written). Counts are summed, failures
    concatenated and setup errors joined; it passes only if every part passed."""
    counts, failures, setup_errors = dict.fromkeys(OUTCOMES, 0), [], []
    for name, done in parts.items():
        if done is None:
            setup_errors.append(f"{name} stopped before it wrote its result")
            continue
        for k in OUTCOMES:
            counts[k] += done["counts"].get(k, 0)
        failures += [(f["test"], f["message"]) for f in done["failures"]]
        if done["setup_error"] is not None:
            setup_errors.append(done["setup_error"])
    result = build(project, sha, counts, failures, "\n".join(setup_errors) if setup_errors else None)
    result["passed"] = result["passed"] and all(done["passed"] for done in parts.values())
    return result


def read(path: str | Path) -> dict | None:
    """A written part, or None when it is missing or unreadable."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write(path: str | Path, result: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def counts_and_failures(stats: dict[str, list]) -> tuple[dict[str, int], list[tuple[str, str]]]:
    """Counts and failures from the terminal reporter's stats, as pytest's own summary counts them."""
    counts = {"passed": len(stats.get("passed", [])), "failed": len(stats.get("failed", [])),
              "errors": len(stats.get("error", [])), "skipped": len(stats.get("skipped", []))}
    failures = [(r.nodeid, r.longreprtext) for key in ("failed", "error") for r in stats.get(key, [])]
    return counts, failures


def _named_path(value: str) -> tuple[str, str]:
    name, sep, path = value.partition("=")
    if not sep or not name or not path:
        raise argparse.ArgumentTypeError(f"expected NAME=PATH, got {value!r}")
    return name, path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Write qa-result.json from the parts of a QA run, or with only "
                                                 "a setup error for a run that stopped before any part")
    parser.add_argument("--out", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--sha", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--setup-error")
    source.add_argument("--part", type=_named_path, action="append", metavar="NAME=PATH")
    args = parser.parse_args(argv)
    if args.setup_error is not None:
        result = build(args.project, args.sha, {}, [], args.setup_error)
    else:
        result = merge(args.project, args.sha, {name: read(path) for name, path in args.part})
    write(args.out, result)


if __name__ == "__main__":
    main()
