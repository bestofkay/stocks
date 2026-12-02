#!/usr/bin/env python3
"""Login, decrypt Coronation Wealth AES-GCM API payloads, dump portfolio shapes."""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from _creds import prompt_credentials  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "coronation_decrypted.json"
BASE = "https://wealth.coronation.ng"
# Observed in layout chunk (client-side AES-GCM key)
KEY_B64 = "24av7LMhnTPv2g8L7NmCS7dpG5+0MJupg7nTcbzbtss="
KEY = base64.b64decode(KEY_B64)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"


def decrypt_payload(payload_b64: str):
    raw = base64.b64decode(payload_b64)
    iv, ct = raw[:12], raw[12:]
    pt = AESGCM(KEY).decrypt(iv, ct, None)
    return json.loads(pt.decode("utf-8"))


def maybe_decrypt(obj):
    if isinstance(obj, dict) and obj.get("encrypted") is True and isinstance(obj.get("payload"), str):
        return decrypt_payload(obj["payload"])
    if isinstance(obj, dict):
        out = dict(obj)
        for k in ("data", "error"):
            if k in out:
                out[k] = maybe_decrypt(out[k])
        return out
    return obj


def scrub(o):
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            lk = str(k).lower()
            if lk in {"token", "access_token", "refresh_token", "password"} and isinstance(v, str) and v:
                out[k] = v[:12] + "...[REDACTED]"
            elif lk in {"account_number", "nuban", "accountno"} and isinstance(v, str) and len(v) > 4:
                out[k] = v[:2] + "***" + v[-2:]
            else:
                out[k] = scrub(v)
        return out
    if isinstance(o, list):
        return [scrub(x) for x in o]
    return o


def main() -> int:
    email, password = prompt_credentials("COR")
    if not email or not password:
        print("Set COR_USER and COR_PASS", file=sys.stderr)
        return 1

    result: dict = {"calls": []}
    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Origin": BASE,
        "Referer": f"{BASE}/",
    }
    with httpx.Client(base_url=BASE, headers=headers, follow_redirects=True, timeout=60.0) as c:
        r = c.post("/api/auth/sign-in", json={"email": email, "password": password})
        login = r.json()
        token = (login.get("data") or {}).get("token")
        if not token:
            print("login failed", r.status_code, login)
            return 1
        auth = {**headers, "Cookie": f"access_token={token}"}
        result["login_flags"] = {k: login["data"].get(k) for k in login["data"] if k not in {"token", "refresh_token"}}

        calls = [
            ("GET", "/api/user/profile", None),
            ("GET", "/api/portfolio/balance", None),
            ("GET", "/api/portfolio/full", None),
            ("GET", "/api/equities/balance", None),
            ("GET", "/api/equities/fund/bank-details", None),
            ("GET", "/api/equities/explore", None),
            ("GET", "/api/equities/top-gainers", None),
            ("GET", "/api/equities/pending-orders", None),
            ("GET", "/api/equities/open-orders", None),
            ("GET", "/api/equities/executed-orders", None),
            ("GET", "/api/equities/trade-history", None),
            ("GET", "/api/equities/calculate-fees", {"symbol": "GTCO", "quantity": "1", "side": "buy"}),
            ("GET", "/api/equities/limit-order-fees", {"symbol": "GTCO", "unit": "1", "price": "70"}),
            ("POST", "/api/equities/stock-details", {"symbol": "GTCO"}),
            ("GET", "/api/equities/stock-details", {"symbol": "GTCO"}),
        ]
        for method, path, params_or_body in calls:
            try:
                if method == "GET":
                    rr = c.get(path, headers=auth, params=params_or_body)
                else:
                    rr = c.post(path, headers=auth, json=params_or_body)
                try:
                    body = rr.json()
                except Exception:
                    body = {"raw": rr.text[:1000]}
                dec = maybe_decrypt(body)
                result["calls"].append(
                    {
                        "method": method,
                        "path": path,
                        "params": params_or_body,
                        "status": rr.status_code,
                        "body": scrub(dec),
                    }
                )
                preview = json.dumps(scrub(dec), default=str)[:220].replace("\n", " ")
                print(method, path, rr.status_code, preview)
            except Exception as exc:
                result["calls"].append({"method": method, "path": path, "error": str(exc)})
                print(method, path, "ERR", exc)

    OUT.write_text(json.dumps(scrub(result), indent=2, default=str), encoding="utf-8")
    print("Wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
