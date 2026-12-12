"""Test data: unique names and Hypothesis strategies for unusual input."""

import uuid

from hypothesis import strategies as st


def unique(prefix: str = "qa") -> str:
    """A name no other test uses, e.g. for resources that must not collide."""
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


ODD_STRINGS = [
    "\u0000",                     # NUL
    "​",                     # zero-width space
    "﻿",                     # byte order mark
    "‮abc",                  # right-to-left override
    "é" * 50,               # combining accents
    "\U0001f600\U0001f469‍\U0001f4bb",  # emoji and a ZWJ sequence
    "퟿￿",         # edges around surrogates and the last BMP code point
    "Ω≈ç√∫",
    "日本語テキスト",
    "<script>alert(1)</script>",
    "'; DROP TABLE x; --",
    "../../etc/passwd",
    "%00%2e%2e",
    "\r\nX-Injected: 1",
]

empty_text = st.just("")
whitespace_text = st.text(alphabet=" \t\r\n 　", min_size=1, max_size=20)
long_text = st.builds(lambda unit, n: unit * n, st.sampled_from(["a", "é", "\U0001f600", "ab "]),
                      st.integers(min_value=1_000, max_value=100_000))
odd_unicode = st.sampled_from(ODD_STRINGS) | st.text(
    alphabet=st.characters(categories=["Cc", "Cf", "Mn", "Co", "Zs", "So"]), min_size=1, max_size=50)
unusual_text = st.one_of(empty_text, whitespace_text, long_text, odd_unicode)
