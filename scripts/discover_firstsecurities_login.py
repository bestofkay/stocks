#!/usr/bin/env python3
"""Probe First Securities myportfolio login page / tech stack."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://myportfolio.first-securities.com"
LOGIN = "/securities/Home/Login"
OUT = ROOT / "logs" / "firstsecurities_discover.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"


def main() -> int:
    result: dict = {"base": BASE, "pages": {}, "forms": [], "scripts": [], "hints": []}
    with httpx.Client(base_url=BASE, headers={"User-Agent": UA}, follow_redirects=True, timeout=45.0) as c:
        r = c.get(LOGIN)
        result["pages"][LOGIN] = {
            "status": r.status_code,
            "url": str(r.url),
            "ctype": r.headers.get("content-type"),
            "len": len(r.text),
            "server": r.headers.get("server"),
            "set_cookie": r.headers.get("set-cookie"),
        }
        (ROOT / "logs" / "firstsecurities_login.html").write_text(r.text, encoding="utf-8")
        # form fields
        for m in re.finditer(r"<form[^>]*>(.*?)</form>", r.text, flags=re.I | re.S):
            chunk = m.group(0)[:4000]
            inputs = re.findall(r'<(?:input|select|button)[^>]*(?:name|id)=["\']([^"\']+)["\'][^>]*>', chunk, flags=re.I)
            action = re.search(r'action=["\']([^"\']*)["\']', chunk, flags=re.I)
            method = re.search(r'method=["\']([^"\']*)["\']', chunk, flags=re.I)
            result["forms"].append(
                {
                    "action": action.group(1) if action else None,
                    "method": method.group(1) if method else None,
                    "fields": inputs[:40],
                    "sample": chunk[:800],
                }
            )
        result["scripts"] = re.findall(r'src=["\']([^"\']+)["\']', r.text)[:80]
        # markers
        text = r.text
        for key in [
            "zanibal",
            "ASP.NET",
            "__VIEWSTATE",
            "__RequestVerificationToken",
            "naya",
            "folio",
            "cititrader",
            "iwnewebiz",
            "/IW",
            "CustomerID",
            "UserName",
            "Password",
            "Login",
        ]:
            if key.lower() in text.lower():
                result["hints"].append(key)
        # try common sibling paths
        for path in [
            "/",
            "/securities/",
            "/securities/Home/",
            "/securities/Account/Login",
            "/iwnewebiz",
            "/IW",
        ]:
            try:
                rr = c.get(path)
                result["pages"][path] = {"status": rr.status_code, "url": str(rr.url), "len": len(rr.text)}
            except Exception as exc:
                result["pages"][path] = {"error": str(exc)}

    OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("Wrote", OUT)
    print("login", result["pages"].get(LOGIN))
    print("hints", result["hints"])
    print("forms", json.dumps(result["forms"], indent=2)[:1500])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
