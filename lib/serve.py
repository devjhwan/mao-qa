"""Start a project as the pytest fixture does, and run a command against it (the Playwright run, the OpenAPI sweep).

    python -m lib.serve projects/<id> [--setup-error-out PATH] -- <command> ...

The command runs in the repository root with QA_PROJECT (the project id), QA_BASE_URL (the started container's
address) and QA_CONTAINER (its name) added to its environment; its exit code is returned. When the project
cannot be pulled, installed or started, the reason is printed and, with --setup-error-out, written there as a qa-result part (lib/result.py).
"""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from lib import ROOT, result
from lib.server import ProjectError, load_project, run_project, source_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start a project and run a command against it")
    parser.add_argument("project_dir", help="the project's directory, projects/<id>")
    parser.add_argument("--setup-error-out", metavar="PATH", help="write a setup error here as a qa-result part")
    parser.add_argument("command", nargs="+", help="the command, after --")
    args = parser.parse_args(argv)
    try:
        project = load_project(args.project_dir)
        # Containers write into the instance's {tmp} as root, so the runner may not be able to remove it.
        with tempfile.TemporaryDirectory(prefix="mao-qa-", ignore_cleanup_errors=True) as workdir, \
                run_project(project, source_dir(), Path(workdir)) as running:
            env = os.environ | {"QA_PROJECT": project.id, "QA_BASE_URL": running.base_url,
                                "QA_CONTAINER": running.container}
            return subprocess.run(args.command, cwd=ROOT, env=env).returncode
    except (ProjectError, OSError) as exc:
        print(f"lib.serve: {exc}", file=sys.stderr)
        if args.setup_error_out:
            result.write(args.setup_error_out, result.part({}, [], str(exc)))
        return 1


if __name__ == "__main__":
    sys.exit(main())
