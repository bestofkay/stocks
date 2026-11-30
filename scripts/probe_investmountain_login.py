#!/usr/bin/env python3
"""Probe InvestMountain ABP login. Env: IM_USER / IM_PASS."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "investmountain_login_probe.json"
BASE = "https://investmountain.com"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def redact(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if any(s in lk for s in ("password", "token", "secret", "authorization", "cookie", "refresh")):
                out[k] = "***" if v else v
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(x) for x in obj[:80]]
    if isinstance(obj, str) and len(obj) > 4000:
        return obj[:4000] + "...<truncated>"
    return obj


def main() -> int:
    user = (os.environ.get("IM_USER") or "").strip()
    password = os.environ.get("IM_PASS") or ""
    if not user or not password:
        print("Set IM_USER and IM_PASS", file=sys.stderr)
        return 1

    result: dict = {"steps": []}
    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Origin": BASE,
        "Referer": BASE + "/user/login",
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
    }

    auth_payloads = [
        {"userNameOrEmailAddress": user, "password": password},
        {"userNameOrEmailAddress": user, "password": password, "rememberClient": True},
        {"emailAddress": user, "password": password},
        {"username": user, "password": password},
    ]
    auth_paths = [
        "/api/TokenAuth/Authenticate",
        "/api/tokenAuth/Authenticate",
        "/api/Account/Authenticate",
        "/api/services/app/Account/Authenticate",
        "/api/services/app/Session/Authenticate",
        "/api/auth/login",
        "/api/login",
    ]

    with httpx.Client(base_url=BASE, headers=headers, follow_redirects=False, timeout=60.0) as c:
        # discover Abp application config
        for path in (
            "/AbpUserConfiguration/GetAll",
            "/api/services/app/Session/GetCurrentLoginInformations",
            "/api/abp/application-configuration",
        ):
            r = c.get(path)
            result["steps"].append({"name": f"GET {path}", "status": r.status_code, "body": r.text[:800]})

        token = None
        for path in auth_paths:
            for payload in auth_payloads[:2]:
                r = c.post(path, json=payload)
                body = r.text[:1500]
                parsed = None
                try:
                    parsed = r.json()
                except Exception:
                    parsed = None
                result["steps"].append(
                    {
                        "name": f"POST {path}",
                        "status": r.status_code,
                        "payload_keys": list(payload),
                        "body": redact(parsed) if parsed is not None else body,
                    }
                )
                print(path, r.status_code, body[:160])
                if r.status_code == 200 and isinstance(parsed, dict):
                    result_obj = parsed.get("result") if "result" in parsed else parsed
                    if isinstance(result_obj, dict):
                        for key in ("accessToken", "access_token", "token"):
                            if result_obj.get(key):
                                token = result_obj[key]
                                break
                    if token:
                        break
            if token:
                break

        if not token:
            OUT.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
            print("NO TOKEN — wrote", OUT)
            return 2

        auth_headers = {"Authorization": f"Bearer {token}"}
        probes = [
            "/api/services/app/Session/GetCurrentLoginInformations",
            "/api/services/app/Profile/GetCurrentUserProfileForEdit",
            "/api/services/app/User/Get",
            "/api/services/app/Customer/Get",
            "/api/services/app/Account/GetAccounts",
            "/api/services/app/Account/GetAll",
            "/api/services/app/Portfolio/Get",
            "/api/services/app/Portfolio/GetPortfolio",
            "/api/services/app/Portfolio/GetHoldings",
            "/api/services/app/Holding/GetAll",
            "/api/services/app/CashAccount/GetAll",
            "/api/services/app/Wallet/Get",
            "/api/services/app/Wallet/GetBalance",
            "/api/services/app/Order/getStockOrders",
            "/api/services/app/MarketData/getSecurityLists",
            "/api/services/app/VirtualAccount/Get",
            "/api/services/app/BankAccount/GetAll",
            "/api/services/app/CustomerAccount/GetAll",
        ]
        for path in probes:
            r = c.get(path, headers=auth_headers)
            try:
                parsed = r.json()
            except Exception:
                parsed = r.text[:1000]
            result["steps"].append({"name": f"GET {path}", "status": r.status_code, "body": redact(parsed)})
            print("GET", path, r.status_code, str(parsed)[:160])

    OUT.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
