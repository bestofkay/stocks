#!/usr/bin/env python3
"""Authorized CSL portal login probe. Credentials from CSL_USER / CSL_PASS.

Writes a redacted transcript to logs/csl_login_probe.json.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "csl_login_probe.json"
BASE = "https://csl.portal.prod.mywealthcare.io"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def redact(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if any(s in lk for s in ("password", "token", "secret", "csrf", "cookie", "authorization")):
                out[k] = "***" if v else v
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(x) for x in obj[:40]]
    if isinstance(obj, str) and len(obj) > 4000:
        return obj[:4000] + "...<truncated>"
    return obj


def main() -> int:
    user = (os.environ.get("CSL_USER") or "").strip().lower()
    password = os.environ.get("CSL_PASS") or ""
    if not user or not password:
        print("Set CSL_USER and CSL_PASS", file=sys.stderr)
        return 1

    result: dict = {"steps": []}
    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Origin": BASE,
        "Referer": BASE + "/auth/signin",
    }
    with httpx.Client(base_url=BASE, headers=headers, follow_redirects=False, timeout=60.0) as c:
        c.cookies.set("mw-tenant-id", "csl", domain="csl.portal.prod.mywealthcare.io")

        r = c.get("/api/portal/tenant-host")
        result["steps"].append({"name": "tenant-host", "status": r.status_code, "body": r.text[:1500]})

        r = c.get("/api/auth/csrf")
        result["steps"].append({"name": "csrf", "status": r.status_code, "cookies": list(c.cookies.keys())})
        csrf = ""
        try:
            csrf = r.json().get("csrfToken") or ""
        except Exception:
            result["steps"][-1]["body"] = r.text[:500]

        r = c.post(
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
        body = r.text[:2000]
        result["steps"].append(
            {
                "name": "callback",
                "status": r.status_code,
                "location": r.headers.get("location"),
                "body": body,
                "cookies": list(c.cookies.keys()),
            }
        )

        r = c.get("/api/auth/session")
        session = {}
        try:
            session = r.json()
        except Exception:
            session = {"raw": r.text[:500]}
        result["steps"].append({"name": "session", "status": r.status_code, "body": redact(session)})

        user_obj = session.get("user") if isinstance(session, dict) else None
        client_id = ""
        currency = "NGN"
        if isinstance(user_obj, dict):
            client_id = str(user_obj.get("clientId") or "")
            currency = str(user_obj.get("valuationCurrency") or "NGN")

        def trpc(path: str, payload):
            # httpBatchLink single-call shape
            encoded = json.dumps({"0": {"json": payload}})
            rr = c.get(
                f"/api/trpc/{path}",
                params={"batch": "1", "input": encoded},
            )
            snippet = rr.text[:4000]
            parsed = None
            try:
                parsed = rr.json()
            except Exception:
                parsed = snippet
            result["steps"].append(
                {
                    "name": path,
                    "status": rr.status_code,
                    "body": redact(parsed) if not isinstance(parsed, str) else parsed,
                }
            )
            return parsed

        if client_id:
            trpc("invest.getInvestmentAccounts", None)
            trpc("invest.getAccountsForClient", client_id)
            trpc("reports.getClientValuationStatementReport", {"clientId": client_id, "currency": currency})
            trpc("position.getMarketList", None)
        else:
            result["steps"].append({"name": "skip-trpc", "reason": "no clientId"})

    OUT.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print("wrote", OUT)
    for step in result["steps"]:
        print(step["name"], step.get("status"), str(step.get("body", step.get("location", "")))[:240])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
