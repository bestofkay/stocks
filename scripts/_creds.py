"""Credential input for discovery/probe scripts.

Never hardcode credentials in scripts. Use ``prompt_credentials`` instead: it
reads ``<PREFIX>_USER`` / ``<PREFIX>_PASS`` from the environment when set
(checking each prefix in order), and otherwise asks the user interactively
(password input is hidden).
"""

from __future__ import annotations

import getpass
import os


def _first_env(names: list[str]) -> str:
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return ""


def prompt_credentials(*prefixes: str, label: str | None = None) -> tuple[str, str]:
    if not prefixes:
        raise ValueError("at least one environment prefix is required")
    name = label or prefixes[0]
    user = _first_env([f"{p}_USER" for p in prefixes]).strip()
    password = _first_env([f"{p}_PASS" for p in prefixes])
    if not user:
        user = input(f"{name} username/email: ").strip()
    if not password:
        password = getpass.getpass(f"{name} password: ")
    if not user or not password:
        raise SystemExit(f"{name} username and password are required.")
    return user, password
