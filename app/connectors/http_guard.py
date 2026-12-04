"""Shared httpx guard: enforce a provider host allow-list on every request, including redirect hops."""

from __future__ import annotations

from typing import Awaitable, Callable

import httpx

from app.core.errors import AppError, ErrorCode


def host_guard_hook(
    is_allowed: Callable[[str], bool],
    provider_name: str,
) -> Callable[[httpx.Request], Awaitable[None]]:
    """Return an httpx ``request`` event hook that blocks hosts outside the allow-list.

    httpx runs request hooks for each hop when ``follow_redirects=True``, so a redirect
    to an unapproved host is stopped before any request (or credential) is sent to it.
    """

    async def _hook(request: httpx.Request) -> None:
        if not is_allowed(str(request.url)):
            raise AppError(
                ErrorCode.NAVIGATION_BLOCKED,
                f"{provider_name} request blocked: host not in provider allow-list",
                status_code=400,
            )

    return _hook
