"""httpx helpers for talking to the project under test.

Clients never use proxy settings from the environment: the project runs on this machine.
"""

import asyncio
from collections.abc import Iterable, Mapping
from typing import Any

import httpx

from lib.server import Project

TIMEOUT = 10


def auth_headers(project: Project) -> dict[str, str]:
    """The headers that authenticate as the project's test user (project.toml [auth.headers])."""
    return dict(project.auth_headers)


def client(base_url: str, headers: Mapping[str, str] | None = None) -> httpx.Client:
    return httpx.Client(base_url=base_url, headers=dict(headers or {}), timeout=TIMEOUT, trust_env=False)


async def _send_all(base_url: str, headers: Mapping[str, str] | None,
                    requests: list[tuple[str, str, dict[str, Any]]]) -> list[httpx.Response]:
    async with httpx.AsyncClient(base_url=base_url, headers=dict(headers or {}), timeout=TIMEOUT,
                                 trust_env=False) as http:
        return await asyncio.gather(*(http.request(method, path, **kw) for method, path, kw in requests))


def send_concurrently(base_url: str, requests: Iterable[tuple[str, str] | tuple[str, str, dict[str, Any]]],
                      headers: Mapping[str, str] | None = None) -> list[httpx.Response]:
    """Send every (method, path[, httpx keyword arguments]) at the same time; answers come back in order."""
    normalized = [(r[0], r[1], r[2] if len(r) > 2 else {}) for r in requests]
    return asyncio.run(_send_all(base_url, headers, normalized))
