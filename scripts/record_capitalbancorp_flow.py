#!/usr/bin/env python3
"""Live Capital Bancorp TradePal connector check (Playwright login).

Credentials: CB_USER / CB_PASS  (TradePal UserID — often not email)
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

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("SCHEDULER_ENABLED", "false")
os.environ.setdefault("DATABASE_URL", "mysql+pymysql://u:p@127.0.0.1:3306/portfolio")
os.environ.setdefault(
    "APP_ENCRYPTION_KEY",
    os.environ.get("APP_ENCRYPTION_KEY")
    or __import__("base64").b64encode(__import__("secrets").token_bytes(32)).decode(),
)
os.environ.setdefault("APP_SECRET_KEY", os.environ.get("APP_SECRET_KEY") or ("x" * 48))

from app.connectors.capitalbancorp.connector import CapitalBancorpConnector  # noqa: E402


def _ser(obj):
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return obj


async def main() -> int:
    user = (os.environ.get("CB_USER") or "").strip()
    password = os.environ.get("CB_PASS") or ""
    if not user or not password:
        print("Set CB_USER and CB_PASS (TradePal UserID + password)", file=sys.stderr)
        return 1

    out = {"recorded_at": datetime.now(timezone.utc).isoformat(), "provider_id": "capitalbancorp", "steps": []}
    conn = CapitalBancorpConnector()
    success = True
    try:
        auth = await conn.authenticate({"username": user, "password": password}, options={"headless": True})
        out["steps"].append({"title": "authenticate", "ok": auth.success, "body": {"status": auth.status, "message": auth.message}})
        print(("OK" if auth.success else "FAIL"), "authenticate", auth.message)
        if not auth.success:
            success = False
        else:
            accounts = await conn.get_accounts()
            out["steps"].append({"title": "get_accounts", "ok": True, "body": [_ser(a) for a in accounts]})
            print("OK get_accounts", len(accounts))
            for acct in accounts:
                holdings = await conn.get_holdings(acct)
                cash = await conn.get_cash_balance(acct)
                summary = await conn.get_portfolio_summary(acct)
                out["steps"].append(
                    {
                        "title": f"portfolio:{acct.external_account_id}",
                        "ok": True,
                        "body": {
                            "holdings": [_ser(h) for h in holdings],
                            "cash": _ser(cash),
                            "summary": _ser(summary),
                        },
                    }
                )
                print("OK portfolio", acct.external_account_id, "holdings", len(holdings), "cash", cash)
    except Exception as exc:
        success = False
        out["steps"].append({"title": "fatal", "ok": False, "body": {"error": str(exc)}})
        print("FATAL", exc)
    finally:
        await conn.disconnect()

    out["success"] = success
    path = ROOT / "logs" / "capitalbancorp_connector_flow.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print("Wrote", path, "success=", success)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
