#!/usr/bin/env python3
"""Retry First Securities login with cookie jar + follow redirects; dump errors."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import httpx
from _creds import prompt_credentials  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://myportfolio.first-securities.com"
LOGIN = "/securities/Home/Login"
OUT = ROOT / "logs" / "firstsecurities_login_attempt.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"


def main() -> int:
    user, password = prompt_credentials("FS")
    if not user or not password:
        print("Set FS_USER and FS_PASS", file=sys.stderr)
        return 1

    result: dict = {}
    with httpx.Client(
        base_url=BASE,
        headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml"},
        follow_redirects=True,
        timeout=60.0,
    ) as c:
        r = c.get(LOGIN)
        # all inputs
        inputs = {}
        for m in re.finditer(r"<input\b([^>]*)>", r.text, flags=re.I):
            tag = m.group(1)
            name_m = re.search(r'\bname=["\']([^"\']+)["\']', tag, flags=re.I)
            if not name_m:
                continue
            name = name_m.group(1)
            type_m = re.search(r'\btype=["\']([^"\']+)["\']', tag, flags=re.I)
            value_m = re.search(r'\bvalue=["\']([^"\']*)["\']', tag, flags=re.I)
            checked = "checked" in tag.lower()
            typ = (type_m.group(1).lower() if type_m else "text")
            if typ == "radio" and not checked:
                continue
            inputs[name] = value_m.group(1) if value_m else ""
        result["input_names"] = list(inputs)
        result["cookies_before"] = dict(c.cookies)

        data = dict(inputs)
        data["UserName"] = user
        data["Password"] = password
        # button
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
        (ROOT / "logs" / "firstsecurities_after_login.html").write_text(resp.text, encoding="utf-8")
        errs = re.findall(
            r'class=["\'][^"\']*(?:validation-summary-errors|text-danger|alert-danger|field-validation-error)[^"\']*["\'][^>]*>(.*?)</(?:div|span|li|ul)>',
            resp.text,
            flags=re.I | re.S,
        )
        title = re.search(r"<title>([^<]+)</title>", resp.text, flags=re.I)
        result["after"] = {
            "status": resp.status_code,
            "url": str(resp.url),
            "len": len(resp.text),
            "title": title.group(1).strip() if title else None,
            "errors_raw": [re.sub(r"<[^>]+>", " ", e).strip()[:300] for e in errs[:10]],
            "cookies": dict(c.cookies),
            "still_login": "Home/Login" in str(resp.url) or "Login - E-Business" in (title.group(1) if title else ""),
        }
        # also try AES key if present in page scripts
        scripts = re.findall(r'src=["\']([^"\']+\.js[^"\']*)["\']', r.text, flags=re.I)
        result["scripts"] = scripts
        for src in scripts:
            if src.startswith("http"):
                continue
            try:
                js = c.get(src).text
            except Exception:
                continue
            if "CryptoJS" in js or "AES" in js or "encrypt" in js.lower():
                result.setdefault("crypto_hits", []).append(src)
                # pull possible key literals
                keys = re.findall(r'["\']([0-9]{16})["\']', js)
                result.setdefault("possible_aes_keys", []).extend(keys[:5])

        print(json.dumps(result["after"], indent=2))
        print("errors", result["after"]["errors_raw"])
        print("crypto", result.get("crypto_hits"), result.get("possible_aes_keys"))

    OUT.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print("Wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
