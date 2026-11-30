#!/usr/bin/env python3
"""Login to Coronation Wealth and probe portfolio/equities/deposit endpoints."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "coronation_api_discover.json"
BASE = "https://wealth.coronation.ng"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"


def main() -> int:
    email = (os.environ.get("COR_USER") or os.environ.get("ATLAS_USER") or "").strip()
    password = os.environ.get("COR_PASS") or os.environ.get("ATLAS_PASS") or ""
    if not email or not password:
        print("Set COR_USER and COR_PASS", file=sys.stderr)
        return 1

    result: dict = {"login": None, "calls": []}
    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Origin": BASE,
        "Referer": f"{BASE}/",
    }
    with httpx.Client(base_url=BASE, headers=headers, follow_redirects=True, timeout=60.0) as c:
        r = c.post("/api/auth/sign-in", json={"email": email, "password": password})
        body = None
        try:
            body = r.json()
        except Exception:
            body = {"raw": r.text[:1000]}
        result["login"] = {
            "status": r.status_code,
            "headers_set_cookie": r.headers.get("set-cookie"),
            "body_keys": list(body.keys()) if isinstance(body, dict) else None,
            "body": body,
        }
        print("login", r.status_code)

        token = None
        refresh = None
        data = body.get("data") if isinstance(body, dict) else None
        if isinstance(data, dict):
            token = data.get("token") or data.get("access_token")
            refresh = data.get("refresh_token")
            if not token and isinstance(data.get("data"), dict):
                inner = data["data"]
                token = inner.get("token") or inner.get("access_token")
                refresh = inner.get("refresh_token")
        if not token and isinstance(body, dict):
            token = body.get("token") or body.get("access_token")

        if not token:
            result["token_missing"] = True
            OUT.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
            print("Wrote", OUT, "(no token)")
            return 1

        result["token_prefix"] = str(token)[:24] + "..."
        result["refresh_prefix"] = (str(refresh)[:24] + "...") if refresh else None
        result["login_flags"] = {
            k: data.get(k)
            for k in (
                "is_profile_complete",
                "is_password_reset",
                "is_email_confirmed",
                "is_bvn_verified",
                "expires_in",
            )
            if isinstance(data, dict)
        }

        auth_variants = {
            "bearer": {**headers, "Authorization": f"Bearer {token}"},
            "raw_auth": {**headers, "Authorization": str(token)},
            "cookie": {**headers, "Cookie": f"access_token={token}"},
            "bearer_cookie": {
                **headers,
                "Authorization": f"Bearer {token}",
                "Cookie": f"access_token={token}",
            },
        }

        # Probe auth style on profile once
        for name, h in auth_variants.items():
            rr = c.get("/api/user/profile", headers=h)
            try:
                b = rr.json()
            except Exception:
                b = {"raw": rr.text[:500]}
            result["calls"].append({"method": "GET", "path": "/api/user/profile", "auth": name, "status": rr.status_code, "body": b})
            print("profile via", name, rr.status_code, str(b)[:100].replace("\n", " "))
            if rr.status_code == 200:
                auth_headers = h
                result["auth_style"] = name
                break
        else:
            auth_headers = auth_variants["bearer"]
            result["auth_style"] = "bearer_fallback"

        paths = [
            ("GET", "/api/portfolio/balance"),
            ("GET", "/api/portfolio/full"),
            ("GET", "/api/equities/balance"),
            ("GET", "/api/equities/fund/bank-details"),
            ("GET", "/api/equities/explore"),
            ("GET", "/api/equities/top-gainers"),
            ("GET", "/api/equities/open-orders"),
            ("GET", "/api/equities/pending-orders"),
            ("GET", "/api/equities/executed-orders"),
            ("GET", "/api/equities/trade-history"),
            ("GET", "/api/products/recommendations"),
            ("GET", "/api/user/risk-profile"),
        ]
        for method, path in paths:
            try:
                rr = c.request(method, path, headers=auth_headers)
                try:
                    b = rr.json()
                except Exception:
                    b = {"raw": rr.text[:1500]}
                entry = {
                    "method": method,
                    "path": path,
                    "status": rr.status_code,
                    "body": b,
                }
                result["calls"].append(entry)
                print(method, path, rr.status_code, type(b).__name__, str(b)[:120].replace("\n", " "))
            except Exception as exc:
                result["calls"].append({"method": method, "path": path, "error": str(exc)})
                print(method, path, "ERR", exc)

        # fee preview / place-trade shapes from JS later; try calculate-fees if query known
        for path, params in [
            ("/api/equities/stock-details", {"symbol": "GTCO"}),
            ("/api/equities/calculate-fees", {"symbol": "GTCO", "quantity": 1, "side": "buy"}),
            ("/api/equities/limit-order-fees", {"symbol": "GTCO", "quantity": 1, "price": 70}),
        ]:
            try:
                rr = c.get(path, headers=auth_headers, params=params)
                try:
                    b = rr.json()
                except Exception:
                    b = {"raw": rr.text[:1000]}
                result["calls"].append({"method": "GET", "path": path, "params": params, "status": rr.status_code, "body": b})
                print("GET", path, rr.status_code, str(b)[:120].replace("\n", " "))
            except Exception as exc:
                result["calls"].append({"method": "GET", "path": path, "error": str(exc)})

    # redact tokens in saved body
    def scrub(o):
        if isinstance(o, dict):
            out = {}
            for k, v in o.items():
                lk = str(k).lower()
                if lk in {"token", "access_token", "refresh_token", "password"} and isinstance(v, str) and v:
                    out[k] = v[:12] + "...[REDACTED]"
                else:
                    out[k] = scrub(v)
            return out
        if isinstance(o, list):
            return [scrub(x) for x in o]
        return o

    OUT.write_text(json.dumps(scrub(result), indent=2, default=str), encoding="utf-8")
    print("Wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
