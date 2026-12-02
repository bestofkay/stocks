#!/usr/bin/env python3
"""Diagnose Afrinvestor connector failures against the live site.

Logs in through the real connector, then calls every endpoint the connector
uses and prints HTTP status + a short response preview for each. Credentials
are prompted for (or read from AFR_USER / AFR_PASS) and never written to disk.
Nothing is ordered or modified: only GET endpoints and the read-only
dedicated-wallet POST are called.

    python scripts/diagnose_afrinvestor.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("SCHEDULER_ENABLED", "false")
os.environ.setdefault("DATABASE_URL", "mysql+pymysql://u:p@127.0.0.1:3306/portfolio")
os.environ.setdefault(
    "APP_ENCRYPTION_KEY",
    __import__("base64").b64encode(__import__("secrets").token_bytes(32)).decode(),
)
os.environ.setdefault("APP_SECRET_KEY", "x" * 48)
os.environ.setdefault("PLAYWRIGHT_HEADLESS", "true")

from _creds import prompt_credentials  # noqa: E402

from app.connectors.afrinvestor import api_paths  # noqa: E402
from app.connectors.afrinvestor.connector import AfrinvestConnector  # noqa: E402


def _preview(text: str, n: int = 300) -> str:
    return " ".join((text or "").split())[:n]


async def _raw(c: AfrinvestConnector, method: str, url: str) -> None:
    page = c._page
    assert page is not None
    if method == "GET":
        r = await page.request.get(url)
    else:
        r = await page.request.post(url, data="{}", headers={"content-type": "application/json"})
    body = await r.text()
    ctype = r.headers.get("content-type", "")
    print(f"  {method} {r.status} [{ctype}] {url}")
    print(f"      {_preview(body)}")


async def main() -> None:
    user, password = prompt_credentials("AFR", label="Afrinvestor")
    c = AfrinvestConnector()
    try:
        print("== authenticate")
        auth = await c.authenticate({"username": user, "password": password})
        password = ""
        print(f"  status={auth.status} success={auth.success} message={auth.message!r}")
        if c._page is not None:
            print(f"  landed on: {c._page.url}")
            cookies = await c._context.cookies()
            print(f"  cookies: {sorted({ck['name'] for ck in cookies})}")
            storage = await c._page.evaluate(
                "() => Object.keys(window.localStorage || {})"
            )
            print(f"  localStorage keys: {storage}")
        if not auth.success:
            return

        print("\n== raw endpoint responses")
        urls = [
            ("GET", api_paths.PORTFOLIO_LIST),
            ("GET", api_paths.PORTFOLIO_NETS),
            ("GET", api_paths.WALLET),
            ("POST", api_paths.WALLET_DEDICATED),
            ("GET", api_paths.equities_list(per_page=5)),
        ]
        for method, url in urls:
            try:
                await _raw(c, method, url)
            except Exception as exc:  # noqa: BLE001
                print(f"  {method} ERROR {url}: {type(exc).__name__}: {exc}")

        print("\n== connector methods (what a sync runs)")
        try:
            accounts = await c.get_accounts()
            print(f"  get_accounts -> {len(accounts)} account(s)")
        except Exception as exc:  # noqa: BLE001
            print(f"  get_accounts FAILED: {type(exc).__name__}: {exc}")
            accounts = []
        for acct in accounts:
            await _raw(c, "GET", api_paths.equity_holdings(acct.external_account_id))
            await _raw(c, "GET", api_paths.equity_orders(acct.external_account_id))
            for name in ("get_holdings", "get_cash_balance", "get_portfolio_summary"):
                try:
                    res = await getattr(c, name)(acct)
                    size = len(res) if isinstance(res, list) else res
                    print(f"  {name}({acct.external_account_id}) -> {size}")
                except Exception as exc:  # noqa: BLE001
                    print(f"  {name} FAILED: {type(exc).__name__}: {exc}")
        try:
            dep = await c.get_deposit_instructions()
            print(f"  get_deposit_instructions -> ok ({type(dep).__name__})")
        except Exception as exc:  # noqa: BLE001
            print(f"  get_deposit_instructions FAILED: {type(exc).__name__}: {exc}")
    finally:
        await c.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
