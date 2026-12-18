#!/usr/bin/env bash
# The "test" check of this repository (CI runs it on every pull request).
# Python: unit tests of lib/, then show that every project's tests are collected without error.
# TypeScript: type check, unit tests of shared/, then list every project's specs (phone and desktop).
# It never starts a project: that is qa.yml's job.
set -euo pipefail
cd "$(dirname "$0")"
python -m pip install -q .
python -m pytest -q tests
python -m pytest -q --collect-only projects
npm ci --no-audit --no-fund
npx tsc -p .
npx playwright test -c shared/unit.config.ts
npx playwright test --list --reporter list --pass-with-no-tests
