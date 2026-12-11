"""Shared QA code. LIMITS are the [tool.mao-qa] limits from pyproject.toml."""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

with (ROOT / "pyproject.toml").open("rb") as f:
    LIMITS = tomllib.load(f)["tool"]["mao-qa"]
