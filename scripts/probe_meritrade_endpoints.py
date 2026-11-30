#!/usr/bin/env python3
"""Probe Meritrade authenticated endpoints after login (read-only).

Credentials: MERIT_USER / MERIT_PASS
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "meritrade_probe.json"
API = "https://api.meritrade.com/api/v1"
REG_KEY = "LbuEbcGXr7qAKICGpEqGs8nrQweMuVmPXRNhLlNPuV9mvj5YBebgPbNUP0vwGmfD"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def redact(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if lk in {"password", "token", "refresh_token", "authorization", "pin"} and isinstance(v, str) and v:
                out[k] = "[REDACTED]" if lk in {"password", "pin"} else v[:16] + "...[REDACTED]"
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(x) for x in obj[:50]]
    return obj


def main() -> int:
    user = (os.environ.get("MERIT_USER") or "").strip()
    password = os.environ.get("MERIT_PASS") or ""
    if not user or not password:
        print("Set MERIT_USER and MERIT_PASS", file=sys.stderr)
        return 1

    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Origin": "https://app.meritrade.com",
        "Referer": "https://app.meritrade.com/",
        "channel": "web",
        "x-registration-key": REG_KEY,
    }
    result: dict = {"steps": []}
    with httpx.Client(base_url=API, headers=headers, timeout=60.0, follow_redirects=True) as c:
        r = c.post("/login", json={"email": user, "password": password})
        body = r.json()
        result["steps"].append({"login": {"status": r.status_code, "body": redact(body)}})
        if r.status_code >= 400 or not body.get("status"):
            OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
            print("login failed", r.status_code)
            return 1
        data = body.get("data") or {}
        token = data.get("token")
        refresh = data.get("refresh_token")
        c.headers["Authorization"] = f"Bearer {token}"

        # refresh probe
        rr = c.post("/auth/refresh-token", json={"refresh_token": refresh})
        try:
            rb = rr.json()
        except Exception:
            rb = {"raw": rr.text[:500]}
        result["steps"].append({"refresh": {"status": rr.status_code, "body": redact(rb)}})
        if rr.status_code < 400 and isinstance(rb, dict) and (rb.get("data") or {}).get("token"):
            token = rb["data"]["token"]
            refresh = rb["data"].get("refresh_token") or refresh
            c.headers["Authorization"] = f"Bearer {token}"

        paths = [
            ("GET", "/user/portfolio", None),
            ("GET", "/user/profile", None),
            ("GET", "/securities", None),
            ("GET", "/securities?page=1&per_page=5", None),
            ("GET", "/user/trade/order/terms", None),
            ("GET", "/user/trade/order/list", None),
        ]
        # portfolio-dependent
        portfolios = (body.get("data") and None)  # noqa — placeholder
        port = c.get("/user/portfolio").json()
        result["steps"].append({"portfolio": redact(port)})
        rows = port.get("data") if isinstance(port, dict) else None
        pid = None
        cash_id = None
        if isinstance(rows, list) and rows:
            pid = rows[0].get("portfolio_id")
            cash_id = rows[0].get("cash_account_id")
        for path in [
            f"/user/portfolio/holdings/{pid}",
            f"/user/balance/{pid}",
            f"/user/available-balance/{pid}",
            f"/user/wallet/account/{pid}",
            f"/user/wallet/account/{cash_id}",
            f"/user/wallet/cash-statement?portfolio_id={pid}",
        ]:
            if "None" in path:
                continue
            resp = c.get(path)
            try:
                jb = resp.json()
            except Exception:
                jb = {"raw": resp.text[:800]}
            result["steps"].append({"get": path, "status": resp.status_code, "body": redact(jb)})

        for method, path, payload in paths[2:]:
            resp = c.request(method, path, json=payload)
            try:
                jb = resp.json()
            except Exception:
                jb = {"raw": resp.text[:800]}
            # trim securities
            if isinstance(jb, dict) and isinstance(jb.get("data"), list) and len(jb["data"]) > 3:
                jb = {**jb, "data": jb["data"][:3], "_truncated": True, "_count": len(jb["data"])}
            elif isinstance(jb, dict) and isinstance(jb.get("data"), dict):
                inner = jb["data"]
                for key in ("securities", "items", "data", "orders"):
                    if isinstance(inner.get(key), list) and len(inner[key]) > 3:
                        jb = {
                            **jb,
                            "data": {**inner, key: inner[key][:3], "_truncated": True, "_count": len(inner[key])},
                        }
                        break
            result["steps"].append({"req": f"{method} {path}", "status": resp.status_code, "body": redact(jb)})

        # order validate dry-run (should fail validation without pin / insufficient — observe shape)
        if pid:
            for payload in [
                {
                    "portfolio_id": pid,
                    "symbol": "GTCO",
                    "side": "BUY",
                    "order_type": "LIMIT",
                    "quantity": 1,
                    "price": 70,
                },
                {
                    "portfolioId": pid,
                    "security": "GTCO",
                    "action": "BUY",
                    "orderType": "LIMIT",
                    "units": 1,
                    "limitPrice": 70,
                },
            ]:
                resp = c.post("/user/trade/order/validate", json=payload)
                try:
                    jb = resp.json()
                except Exception:
                    jb = {"raw": resp.text[:800]}
                result["steps"].append(
                    {"validate": {"status": resp.status_code, "payload_keys": list(payload), "body": redact(jb)}}
                )

    OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("Wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
