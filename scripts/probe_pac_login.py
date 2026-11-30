#!/usr/bin/env python3
"""Authorized PAC Securities MyWealthCare login + tRPC probe. Env: PAC_USER / PAC_PASS."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "pac_login_probe.json"
BASE = "https://pac-sec.portal.prod.mywealthcare.io"
TENANT = "pac-sec"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def redact(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if any(s in lk for s in ("password", "token", "secret", "csrf", "cookie", "authorization", "jwt")):
                out[k] = "***" if v else v
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(x) for x in obj[:60]]
    if isinstance(obj, str) and len(obj) > 6000:
        return obj[:6000] + "...<truncated>"
    return obj


def main() -> int:
    user = (os.environ.get("PAC_USER") or "").strip()
    password = os.environ.get("PAC_PASS") or ""
    if not user or not password:
        print("Set PAC_USER and PAC_PASS", file=sys.stderr)
        return 1

    result: dict = {"steps": []}
    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Origin": BASE,
        "Referer": BASE + "/auth/signin",
    }
    with httpx.Client(base_url=BASE, headers=headers, follow_redirects=False, timeout=60.0) as c:
        c.cookies.set("mw-tenant-id", TENANT, domain="pac-sec.portal.prod.mywealthcare.io")

        r = c.get("/api/portal/tenant-host")
        result["steps"].append({"name": "tenant-host", "status": r.status_code, "body": r.text[:2000]})

        r = c.get("/api/auth/csrf")
        csrf = ""
        try:
            csrf = r.json().get("csrfToken") or ""
        except Exception:
            pass
        result["steps"].append({"name": "csrf", "status": r.status_code, "cookies": list(c.cookies.keys())})

        # try username as given and lowercased
        for attempt_user in (user, user.lower()):
            r = c.post(
                "/api/auth/callback/credentials",
                data={
                    "csrfToken": csrf,
                    "username": attempt_user,
                    "password": password,
                    "twoFactorToken": "",
                    "callbackUrl": BASE + "/dashboard",
                    "json": "true",
                    "redirect": "false",
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            body = r.text[:2000]
            result["steps"].append(
                {
                    "name": f"callback:{attempt_user}",
                    "status": r.status_code,
                    "location": r.headers.get("location"),
                    "body": body,
                    "cookies": list(c.cookies.keys()),
                }
            )
            r = c.get("/api/auth/session")
            try:
                session = r.json()
            except Exception:
                session = {"raw": r.text[:500]}
            result["steps"].append({"name": f"session:{attempt_user}", "status": r.status_code, "body": redact(session)})
            if isinstance(session, dict) and session.get("user"):
                break

        user_obj = session.get("user") if isinstance(session, dict) else None
        client_id = ""
        currency = "NGN"
        if isinstance(user_obj, dict):
            client_id = str(user_obj.get("clientId") or user_obj.get("id") or "")
            currency = str(user_obj.get("valuationCurrency") or "NGN")

        def trpc_get(path: str, payload):
            encoded = json.dumps({"0": {"json": payload}})
            rr = c.get(f"/api/trpc/{path}", params={"batch": "1", "input": encoded})
            try:
                parsed = rr.json()
            except Exception:
                parsed = rr.text[:4000]
            result["steps"].append({"name": path, "status": rr.status_code, "body": redact(parsed)})
            return parsed

        def trpc_mut(path: str, payload):
            # mutation batch POST
            body = json.dumps({"0": {"json": payload}})
            rr = c.post(
                f"/api/trpc/{path}?batch=1",
                content=body,
                headers={"Content-Type": "application/json"},
            )
            try:
                parsed = rr.json()
            except Exception:
                parsed = rr.text[:4000]
            result["steps"].append({"name": f"MUT:{path}", "status": rr.status_code, "body": redact(parsed)})
            return parsed

        procs = [
            ("invest.getInvestmentAccounts", None),
            ("invest.getAccountsForClient", client_id or None),
            ("reports.getClientValuationStatementReport", {"clientId": client_id, "currency": currency} if client_id else None),
            ("position.getMarketList", None),
            ("position.getClientPositions", client_id or None),
            ("cash.getClientCashBalances", client_id or None),
            ("cash.getCashAccounts", client_id or None),
            ("banking.getClientBankAccounts", client_id or None),
            ("banking.getVirtualAccounts", client_id or None),
            ("banking.getNubanAccounts", client_id or None),
            ("order.getOrders", client_id or None),
            ("trade.getOrders", client_id or None),
            ("invest.getPortfolioSummary", client_id or None),
            ("client.getClient", client_id or None),
            ("user.getProfile", None),
        ]
        if client_id or True:
            for name, payload in procs:
                if payload is None and name.endswith("ForClient"):
                    continue
                try:
                    trpc_get(name, payload)
                except Exception as exc:
                    result["steps"].append({"name": name, "error": str(exc)})

    OUT.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print("wrote", OUT)
    for step in result["steps"]:
        print(step.get("name"), step.get("status"), str(step.get("body", step.get("error", "")))[:220])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
