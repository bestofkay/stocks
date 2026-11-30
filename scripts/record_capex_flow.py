#!/usr/bin/env python3
"""Live Capital Express connector check.

Credentials: CAPEX_USER / CAPEX_PASS
Writes a redacted transcript to logs/capex_connector_flow.json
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

from app.connectors.capex.connector import CapexConnector  # noqa: E402
from app.core.errors import AppError  # noqa: E402

OUT = ROOT / "logs" / "capex_connector_flow.json"


def _ser(obj):
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return obj


async def main() -> int:
    user = (os.environ.get("CAPEX_USER") or "").strip()
    password = os.environ.get("CAPEX_PASS") or ""
    if not user or not password:
        print("Set CAPEX_USER and CAPEX_PASS", file=sys.stderr)
        return 1

    steps: list[dict] = []
    conn = CapexConnector()
    success = True

    def record(title: str, ok: bool, body):
        steps.append({"title": title, "ok": ok, "body": body})
        print(f"[{'OK' if ok else 'FAIL'}] {title}", flush=True)

    try:
        try:
            auth = await conn.authenticate({"username": user, "password": password})
            record("authenticate", auth.success, {"status": auth.status, "message": auth.message})
            if not auth.success:
                success = False
        except AppError as exc:
            record("authenticate", False, {"message": exc.message, "code": exc.code.value})
            success = False
            auth = None

        if success:
            try:
                accounts = await conn.get_accounts()
                record("get_accounts", True, {"count": len(accounts), "accounts": [_ser(a) for a in accounts]})
            except AppError as exc:
                record("get_accounts", False, {"message": exc.message})
                success = False
                accounts = []

            holdings_all = []
            for acct in accounts:
                try:
                    holdings = await conn.get_holdings(acct)
                    cash = await conn.get_cash_balance(acct)
                    summary = await conn.get_portfolio_summary(acct)
                    holdings_all.extend([_ser(h) for h in holdings])
                    record("get_holdings", True, {"count": len(holdings), "holdings": [_ser(h) for h in holdings]})
                    record("get_cash_balance", True, _ser(cash))
                    record("get_portfolio_summary", True, _ser(summary))
                except AppError as exc:
                    record("portfolio", False, {"message": exc.message})
                    success = False

            try:
                funds = await conn.list_instruments(market_id="FUNDS", per_page=5)
                ipos = await conn.list_instruments(market_id="IPO", per_page=5)
                record(
                    "list_instruments",
                    True,
                    {"funds": funds.total, "ipos": ipos.total},
                )
            except AppError as exc:
                record("list_instruments", False, {"message": exc.message})
                success = False
    finally:
        await conn.disconnect()

    payload = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "provider": "capex",
        "success": success,
        "steps": steps,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2, default=_ser), encoding="utf-8")
    print("Wrote", OUT, "success=" + str(success))
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
