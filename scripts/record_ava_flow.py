#!/usr/bin/env python3
"""Live AVA Securities connector check — auth, accounts, holdings, cash.

Credentials: AVA_USER / AVA_PASS. Read-only. Nothing is sent to the order page.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.connectors.ava.connector import AvaConnector  # noqa: E402
from _creds import prompt_credentials  # noqa: E402

OUT = ROOT / "logs" / "ava_connector_flow.json"


def _ser(obj):
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return obj


async def main() -> int:
    user, password = prompt_credentials("AVA")
    if not user or not password:
        print("Set AVA_USER and AVA_PASS", file=sys.stderr)
        return 1

    steps: list[dict] = []
    conn = AvaConnector()
    success = True

    def record(title: str, ok: bool, body):
        steps.append({"title": title, "ok": ok, "body": body})
        print(f"[{'OK' if ok else 'FAIL'}] {title}", flush=True)

    try:
        auth = await conn.authenticate({"username": user, "password": password})
        record("authenticate", auth.success, {"status": auth.status, "message": auth.message})
        if not auth.success:
            success = False
            raise SystemExit(1)

        accounts = await conn.get_accounts()
        record("get_accounts", bool(accounts), {"count": len(accounts), "accounts": [_ser(a) for a in accounts]})
        if not accounts:
            success = False

        holdings_all = []
        cash_map = {}
        summaries = {}
        for acct in accounts:
            holdings = await conn.get_holdings(acct)
            cash = await conn.get_cash_balance(acct)
            summary = await conn.get_portfolio_summary(acct)
            holdings_all.extend([_ser(h) for h in holdings])
            cash_map[acct.external_account_id] = _ser(cash)
            summaries[acct.external_account_id] = _ser(summary)
        record("get_holdings", bool(holdings_all), {"count": len(holdings_all), "holdings": holdings_all})
        record("get_cash_balance", any(value not in (None, "") for value in cash_map.values()), cash_map)
        record("get_portfolio_summary", all(item is not None for item in summaries.values()), summaries)
        if not holdings_all or not any(value not in (None, "") for value in cash_map.values()):
            success = False
    except SystemExit:
        success = False
    except Exception as exc:
        success = False
        record("fatal", False, {"error": str(exc)})
        print("FATAL", exc, file=sys.stderr)
    finally:
        await conn.disconnect()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps(
            {
                "recorded_at": datetime.now(timezone.utc).isoformat(),
                "success": success,
                "provider_id": "ava",
                "steps": steps,
            },
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    print("Wrote", OUT, "success=", success)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
