#!/usr/bin/env python3
"""PAC equity list + order validate + settlement banks. Prompts for credentials (or PAC_USER / PAC_PASS)."""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
from pathlib import Path

import httpx
from _creds import prompt_credentials  # noqa: E402

BASE = "https://pac-sec.portal.prod.mywealthcare.io"
TENANT = "pac-sec"
OUT = Path("logs/pac_api_probe3.json")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"


def unwrap(raw):
    if isinstance(raw, list) and raw:
        item = raw[0]
        if "result" in item:
            data = item["result"].get("data", {})
            return data.get("json", data) if isinstance(data, dict) else data
        if "error" in item:
            return {"error": item["error"]}
    return raw


def main() -> None:
    user, password = prompt_credentials("PAC")
    out: dict = {}
    headers = {"User-Agent": UA, "Accept": "application/json", "Origin": BASE, "Referer": BASE + "/auth/signin"}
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
        session = c.get("/api/auth/session").json()["user"]
        client_id = session["clientId"]
        accounts = unwrap(
            c.get(
                "/api/trpc/invest.getAccountsForClient",
                params={"batch": "1", "input": json.dumps({"0": {"json": client_id}})},
            ).json()
        )
        acct = accounts[0]
        acct_id = acct["id"]

        def q(path, payload):
            rr = c.get(f"/api/trpc/{path}", params={"batch": "1", "input": json.dumps({"0": {"json": payload}})})
            data = unwrap(rr.json())
            out[path] = {"status": rr.status_code, "data": data}
            print(path, rr.status_code, str(data)[:200])
            return data

        def mut(path, payload):
            rr = c.post(
                f"/api/trpc/{path}?batch=1",
                content=json.dumps({"0": {"json": payload}}),
                headers={"Content-Type": "application/json"},
            )
            data = unwrap(rr.json())
            out[f"MUT:{path}"] = {"status": rr.status_code, "input": payload, "data": data}
            print("MUT", path, rr.status_code, str(data)[:240])
            return data

        q("position.listEquityByMarketCode", "NGX")
        q("position.listEquityByMarketCode", {"marketCode": "NGX", "page": 0, "size": 5, "sort": "secId", "order": "asc"})
        # try cursor/page object variants seen in tRPC
        q("invest.listOpenExchangeOrders", {"accountId": acct_id, "assetType": "EQUITY"})
        q("crm.listApprovedSettlementBanks", {})
        q("invest.listActivePaymentGateways", {})

        expires = (date.today() + timedelta(days=1)).isoformat()
        order_body = {
            "side": "BUY",
            "tif": "DAY",
            "marketCode": "NGX",
            "secId": "GTCO",
            "requestedQty": 1,
            "orderType": "MARKET",
            "limitPrice": None,
            "stopPrice": None,
            "numberOfLegs": 1,
            "assetType": "EQUITY",
            "expires": expires,
            "autoApprove": False,
            "allOrNone": False,
            "accountId": acct_id,
            "tradingAccountNo": acct.get("tradingAccountNo"),
            "currency": "NGN",
            "notes": "",
        }
        mut("order.validateOrder", order_body)
        # alternate: side field named differently
        mut("order.validateOrder", {**order_body, "orderType": "BUY", "priceType": "MARKET", "side": "BUY"})

    OUT.write_text(json.dumps(out, indent=2, default=str)[:200000], encoding="utf-8")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
