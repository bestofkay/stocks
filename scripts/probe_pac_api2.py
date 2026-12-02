#!/usr/bin/env python3
"""Deeper PAC tRPC probe after login. Env: PAC_USER / PAC_PASS."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx
from _creds import prompt_credentials  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "pac_api_probe.json"
BASE = "https://pac-sec.portal.prod.mywealthcare.io"
TENANT = "pac-sec"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"


def redact(obj, depth=0):
    if depth > 8:
        return "..."
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if any(s in lk for s in ("password", "token", "secret", "csrf", "authorization", "jwt", "cookie")):
                out[k] = "***"
            else:
                out[k] = redact(v, depth + 1)
        return out
    if isinstance(obj, list):
        return [redact(x, depth + 1) for x in obj[:80]]
    if isinstance(obj, str) and len(obj) > 2000:
        return obj[:2000] + "...<truncated>"
    return obj


def unwrap(parsed):
    if isinstance(parsed, list) and parsed:
        item = parsed[0]
        if isinstance(item, dict) and "result" in item:
            data = item["result"].get("data", {})
            if isinstance(data, dict) and "json" in data:
                return data["json"]
        if isinstance(item, dict) and "error" in item:
            return {"error": item["error"]}
    return parsed


def main() -> int:
    user, password = prompt_credentials("PAC")
    result: dict = {"calls": []}
    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Origin": BASE,
        "Referer": BASE + "/auth/signin",
    }
    with httpx.Client(base_url=BASE, headers=headers, follow_redirects=False, timeout=60.0) as c:
        c.cookies.set("mw-tenant-id", TENANT, domain="pac-sec.portal.prod.mywealthcare.io")
        csrf = c.get("/api/auth/csrf").json()["csrfToken"]
        c.post(
            "/api/auth/callback/credentials",
            data={
                "csrfToken": csrf,
                "username": user,
                "password": password,
                "twoFactorToken": "",
                "callbackUrl": BASE + "/dashboard",
                "json": "true",
                "redirect": "false",
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        session = c.get("/api/auth/session").json()
        user_obj = session["user"]
        client_id = user_obj["clientId"]
        currency = user_obj.get("valuationCurrency") or "NGN"
        result["session_user"] = redact(user_obj)

        def q(path, payload):
            enc = json.dumps({"0": {"json": payload}})
            rr = c.get(f"/api/trpc/{path}", params={"batch": "1", "input": enc})
            try:
                raw = rr.json()
            except Exception:
                raw = rr.text
            data = unwrap(raw)
            result["calls"].append({"path": path, "status": rr.status_code, "input": payload, "data": redact(data)})
            print(path, rr.status_code, type(data).__name__, str(data)[:180])
            return data

        def mut(path, payload):
            body = json.dumps({"0": {"json": payload}})
            rr = c.post(f"/api/trpc/{path}?batch=1", content=body, headers={"Content-Type": "application/json"})
            try:
                raw = rr.json()
            except Exception:
                raw = rr.text
            data = unwrap(raw)
            result["calls"].append({"path": f"MUT:{path}", "status": rr.status_code, "input": payload, "data": redact(data)})
            print("MUT", path, rr.status_code, str(data)[:180])
            return data

        accounts = q("invest.getAccountsForClient", client_id)
        acct_id = None
        if isinstance(accounts, list) and accounts:
            acct_id = accounts[0].get("id")
            result["account0_keys"] = sorted(accounts[0].keys())

        q("invest.getInvestmentAccounts", None)
        val = q("reports.getClientValuationStatementReport", {"clientId": client_id, "currency": currency})
        if isinstance(val, dict):
            result["valuation_keys"] = sorted(val.keys())
            for k in ("positions", "holdings", "securities", "accounts", "cash", "summary", "lines", "assetClasses"):
                if k in val:
                    v = val[k]
                    result[f"valuation.{k}"] = {
                        "type": type(v).__name__,
                        "len": len(v) if hasattr(v, "__len__") else None,
                        "sample": redact(v[:2] if isinstance(v, list) else v),
                    }

        markets = q("position.getMarketList", None)
        market_code = None
        if isinstance(markets, dict) and markets.get("content"):
            market_code = markets["content"][0].get("marketCode")
            result["markets"] = markets["content"]

        if market_code:
            eq = q("position.listEquityByMarketCode", {"marketCode": market_code, "page": 0, "size": 5})
            if isinstance(eq, dict):
                result["equity_page_keys"] = sorted(eq.keys())
                if eq.get("content"):
                    result["equity0_keys"] = sorted(eq["content"][0].keys())
                    result["equity0"] = redact(eq["content"][0])

        q("banking.getDepositAccountsForClient", client_id)
        q("banking.getAccountsForClient", client_id)
        q("crm.listApprovedSettlementBanks", None)

        if acct_id:
            q("invest.listAccountCashTransactions", {"accountId": acct_id, "page": 0, "size": 20})
            q("invest.listOpenExchangeOrders", {"accountId": acct_id})
            q("order.listAccountEquityOrders", {"accountId": acct_id, "page": 0, "size": 20})
            q("invest.listAccountOrdersAndFundTransactions", {"accountId": acct_id, "page": 0, "size": 20})
            q("reports.getSubAccountStatement", {"accountId": acct_id, "currency": currency})
            q("position.getPortfolioPositionForSecurity", {"accountId": acct_id})

        # funding
        q("invest.listActivePaymentGateways", None)
        if acct_id:
            mut("invest.initiateGatewayFunding", {"accountId": acct_id, "amount": 1000, "currency": "NGN"})

        # order validate dry-run if we have a symbol
        if acct_id and market_code and isinstance(result.get("equity0"), dict):
            sec = result["equity0"]
            payload = {
                "accountId": acct_id,
                "marketCode": market_code,
                "secId": sec.get("secId") or sec.get("id"),
                "symbol": sec.get("symbol") or sec.get("secCode"),
                "side": "BUY",
                "orderType": "MARKET",
                "quantity": 1,
            }
            # try a few shapes
            for p in (
                payload,
                {**payload, "action": "BUY", "units": 1},
                {"accountId": acct_id, "orderSide": "BUY", "orderType": "MARKET", "quantity": 1,
                 "securityId": sec.get("id"), "marketCode": market_code},
            ):
                mut("order.validateOrder", p)

    OUT.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
