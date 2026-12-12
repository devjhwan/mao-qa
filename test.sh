#!/usr/bin/env bash
# The "test" check of this repository (CI runs it on every pull request).
# Unit tests of lib/, then show that every project's tests are collected without error.
# It never starts a project: that is qa.yml's job.
set -euo pipefail
cd "$(dirname "$0")"
python -m pip install -q .
python -m pytest -q tests
python -m pytest -q --collect-only projects
