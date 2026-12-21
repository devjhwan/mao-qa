"""Start a project as the pytest fixture does, and run a command against it (the Playwright run, the OpenAPI sweep).

    python -m lib.serve projects/<id> [--setup-error-out PATH] -- <command> ...

The command runs in the repository root with QA_PROJECT (the project id), QA_BASE_URL (the started container's
address) and QA_CONTAINER (its name) added to its environment; its exit code is returned. The extra instances
project.toml declares ([instances.<name>]) are started next to it, and their addresses are passed as
QA_BASE_URL_<NAME>. When the project cannot be pulled, installed or started, the reason is printed and, with --setup-error-out, written there as a qa-result part (lib/result.py).
"""

import argparse
import os
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

from lib import ROOT, result
from lib.server import ProjectError, load_project, run_project, source_dir, start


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
                run_project(project, source_dir(), Path(workdir)) as running, ExitStack() as instances:
            env = os.environ | {"QA_PROJECT": project.id, "QA_BASE_URL": running.base_url,
                                "QA_CONTAINER": running.container}
            for name, instance in project.instances.items():
                started = instances.enter_context(
                    start(instance, running.installation, Path(workdir) / "instances" / name))
                env[f"QA_BASE_URL_{name.upper()}"] = started.base_url
            return subprocess.run(args.command, cwd=ROOT, env=env).returncode
    except (ProjectError, OSError) as exc:
        print(f"lib.serve: {exc}", file=sys.stderr)
        if args.setup_error_out:
            result.write(args.setup_error_out, result.part({}, [], str(exc)))
        return 1


if __name__ == "__main__":
    sys.exit(main())
