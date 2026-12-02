#!/usr/bin/env python3
"""InvestMountain API probe against remoteServiceBaseUrl :21021. Env: IM_USER / IM_PASS."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx
from _creds import prompt_credentials  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "investmountain_api_probe.json"
APP = "https://investmountain.com"
API = "https://investmountain.com:21021"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def redact(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if any(s in lk for s in ("password", "token", "secret", "authorization", "refresh", "cookie")):
                out[k] = "***" if v else v
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(x) for x in obj[:100]]
    if isinstance(obj, str) and len(obj) > 5000:
        return obj[:5000] + "...<truncated>"
    return obj


def main() -> int:
    user, password = prompt_credentials("IM")
    result: dict = {"steps": []}
    headers = {
        "User-Agent": UA,
        "Accept": "application/json",
        "Origin": APP,
        "Referer": APP + "/user/login",
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
    }
    with httpx.Client(base_url=API, headers=headers, timeout=60.0, follow_redirects=True) as c:
        conf = httpx.get(APP + "/Home/Configuration", headers={"User-Agent": UA}, timeout=30)
        result["config"] = conf.json()

        r = c.post(
            "/api/TokenAuth/Authenticate",
            json={
                "userNameOrEmailAddress": user,
                "password": password,
                "rememberClient": True,
            },
        )
        try:
            auth = r.json()
        except Exception:
            auth = {"raw": r.text[:1000]}
        result["steps"].append({"name": "Authenticate", "status": r.status_code, "body": redact(auth)})
        print("auth", r.status_code, str(redact(auth))[:300])
        token = None
        if isinstance(auth, dict):
            res = auth.get("result") or {}
            token = res.get("accessToken")
        if not token:
            OUT.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
            return 2

        auth_h = {"Authorization": f"Bearer {token}"}

        def get(path, params=None):
            rr = c.get(path, headers=auth_h, params=params)
            try:
                data = rr.json()
            except Exception:
                data = rr.text[:1500]
            result["steps"].append({"name": path, "status": rr.status_code, "body": redact(data)})
            print(path, rr.status_code, str(data)[:220])
            return data

        def post(path, payload):
            rr = c.post(path, headers=auth_h, json=payload)
            try:
                data = rr.json()
            except Exception:
                data = rr.text[:1500]
            result["steps"].append({"name": f"POST {path}", "status": rr.status_code, "body": redact(data)})
            print("POST", path, rr.status_code, str(data)[:220])
            return data

        session = get("/api/services/app/Session/GetCurrentLoginInformations")
        get("/AbpUserConfiguration/GetAll")
        # dashboard endpoints from JS
        for path in (
            "/api/services/app/Order/GetDashAccountBalance",
            "/api/services/app/BackOffice/GetDashAccountPortfolioHolding",
            "/api/services/app/BackOffice/GetDashAccountPortfolioValuation",
            "/api/services/app/Order/getStockOrders",
            "/api/services/app/MarketData/getSecurityLists",
            "/api/services/app/MarketData/GetMarketStats",
            "/api/services/app/order/getOrderTransactionSummary",
            "/api/services/app/Account/IsTenantAvailable",
        ):
            get(path)

        # try with account number seen on dashboard
        acct = "138059407"
        for path in (
            "/api/services/app/Order/GetDashAccountBalance",
            "/api/services/app/BackOffice/GetDashAccountPortfolioHolding",
            "/api/services/app/BackOffice/GetDashAccountPortfolioValuation",
        ):
            get(path, params={"accountNumber": acct})
            get(path, params={"AccountNumber": acct})
            get(path, params={"accountNo": acct})
            post(path, {"accountNumber": acct})

        # deposit / bank
        for path in (
            "/api/services/app/Customer/GetBankDetails",
            "/api/services/app/Customer/GetVirtualAccount",
            "/api/services/app/Customer/GetFundingAccount",
            "/api/services/app/Wallet/GetVirtualAccount",
            "/api/services/app/Account/GetVirtualAccounts",
            "/api/services/app/BankAccount/GetAll",
        ):
            get(path)

        # order payload sniff via validate-ish send with tiny qty may be destructive; just inspect SendNewOrder presence
        # try getSecurityLists structure
        secs = get("/api/services/app/MarketData/getSecurityLists")
        if isinstance(secs, dict) and secs.get("result"):
            res = secs["result"]
            sample = res[0] if isinstance(res, list) and res else res
            result["security_sample"] = redact(sample)

    OUT.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
