#!/usr/bin/env python3
"""Login (AES password) to First Securities and map CustInfo/Trade pages."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.connectors.zanibal_iw.base import aes_cryptojs_encrypt  # noqa: E402
from _creds import prompt_credentials  # noqa: E402

BASE = "https://myportfolio.first-securities.com"
LOGIN = "/securities/Home/Login"
AES_KEY = "9168114071464376"
OUT = ROOT / "logs" / "firstsecurities_api_discover.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"


def main() -> int:
    user, password = prompt_credentials("FS")
    if not user or not password:
        print("Set FS_USER and FS_PASS", file=sys.stderr)
        return 1

    result: dict = {"pages": {}, "nav_links": []}
    with httpx.Client(
        base_url=BASE,
        headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml"},
        follow_redirects=True,
        timeout=60.0,
    ) as c:
        r = c.get(LOGIN)
        fields = {}
        for m in re.finditer(r"<input\b([^>]*)>", r.text, flags=re.I):
            tag = m.group(1)
            name_m = re.search(r'\bname=["\']([^"\']+)["\']', tag, flags=re.I)
            if not name_m:
                continue
            name = name_m.group(1)
            type_m = re.search(r'\btype=["\']([^"\']+)["\']', tag, flags=re.I)
            value_m = re.search(r'\bvalue=["\']([^"\']*)["\']', tag, flags=re.I)
            typ = (type_m.group(1).lower() if type_m else "text")
            if typ == "radio" and "checked" not in tag.lower():
                continue
            fields[name] = value_m.group(1) if value_m else ""

        data = dict(fields)
        data["UserName"] = user
        data["Password"] = aes_cryptojs_encrypt(password, AES_KEY)
        data["loginBtn"] = "Sign In"

        resp = c.post(
            LOGIN,
            data=data,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": BASE,
                "Referer": f"{BASE}{LOGIN}",
            },
        )
        title = re.search(r"<title>([^<]+)</title>", resp.text, flags=re.I)
        result["login"] = {
            "status": resp.status_code,
            "url": str(resp.url),
            "title": title.group(1).strip() if title else None,
            "len": len(resp.text),
            "still_login": "Home/Login" in str(resp.url),
        }
        (ROOT / "logs" / "firstsecurities_home.html").write_text(resp.text, encoding="utf-8")
        print("login", result["login"])
        if result["login"]["still_login"]:
            errs = re.findall(r"alert-danger.*?>(.*?)</div>", resp.text, flags=re.I | re.S)
            print("errors", [re.sub(r"<[^>]+>", "", e).strip()[:200] for e in errs[:5]])
            OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
            return 1

        links = sorted(
            set(re.findall(r'href=["\'](/securities/[^"\'#]+)["\']', resp.text, flags=re.I))
        )
        result["nav_links"] = links
        print("nav", len(links))
        for link in links:
            print(" ", link)

        # Standard Zanibal IW paths under /securities
        candidates = list(links)
        for guess in [
            "/securities/",
            "/securities/Home/Index",
            "/securities/CustInfo/AccountStatement",
            "/securities/CustInfo/ChartSummaryPerStock",
            "/securities/CustInfo/PortfolioHoldings",
            "/securities/CustInfo/PortfolioTransactions",
            "/securities/Trade/Trade",
            "/securities/Trade/OrderBook",
            "/securities/Market/MarketStatistics",
            "/securities/Market/MarketWatch",
            "/securities/Reports/AccountStatement",
        ]:
            if guess not in candidates:
                candidates.append(guess)

        for path in candidates:
            try:
                rr = c.get(path)
                t = re.search(r"<title>([^<]+)</title>", rr.text, flags=re.I)
                title_t = t.group(1).strip() if t else None
                login_redir = "Home/Login" in str(rr.url)
                result["pages"][path] = {
                    "status": rr.status_code,
                    "url": str(rr.url),
                    "len": len(rr.text),
                    "title": title_t,
                    "login_redirect": login_redir,
                    "has_table": "<table" in rr.text.lower(),
                }
                if rr.status_code == 200 and not login_redir and len(rr.text) > 800:
                    safe = path.strip("/").replace("/", "_")[:90]
                    (ROOT / "logs" / f"firstsecurities_{safe}.html").write_text(rr.text, encoding="utf-8")
                print(path, rr.status_code, title_t, "LOGIN" if login_redir else "")
            except Exception as exc:
                result["pages"][path] = {"error": str(exc)}
                print(path, "ERR", exc)

    OUT.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print("Wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
