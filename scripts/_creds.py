"""Credential input for discovery/probe scripts.

Never hardcode credentials in scripts. Use ``prompt_credentials`` instead: it reads
``<PREFIX>_USER`` / ``<PREFIX>_PASS`` from the environment when set, and otherwise
asks the user interactively (password input is hidden).
"""

from __future__ import annotations

import getpass
import os


def prompt_credentials(prefix: str, label: str | None = None) -> tuple[str, str]:
    name = label or prefix
    user = (os.environ.get(f"{prefix}_USER") or "").strip()
    password = os.environ.get(f"{prefix}_PASS") or ""
    if not user:
        user = input(f"{name} username: ").strip()
    if not password:
        password = getpass.getpass(f"{name} password: ")
    if not user or not password:
        raise SystemExit(f"{name} username and password are required.")
    return user, password
