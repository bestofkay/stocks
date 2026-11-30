#!/usr/bin/env python3
"""Probe Coronation Wealth (wealth.coronation.ng) login/API surface."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "coronation_discover.json"
BASE = "https://wealth.coronation.ng"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"


def main() -> int:
    headers = {"User-Agent": UA, "Accept": "text/html,application/json"}
    result: dict = {"base": BASE, "pages": {}, "scripts": [], "hints": []}
    with httpx.Client(base_url=BASE, headers=headers, follow_redirects=True, timeout=45.0) as c:
        r = c.get("/")
        result["pages"]["/"] = {
            "status": r.status_code,
            "url": str(r.url),
            "ctype": r.headers.get("content-type"),
            "len": len(r.text),
        }
        (ROOT / "logs" / "coronation_home.html").write_text(r.text, encoding="utf-8")
        scripts = re.findall(r'src=["\']([^"\']+)["\']', r.text)
        result["scripts"] = scripts
        # absolute API-ish strings in HTML
        urls = sorted(set(re.findall(r"https?://[a-zA-Z0-9._~:/?#\[\]@!$&'()*+,;=%-]+", r.text)))
        result["absolute_urls"] = urls[:100]
        for path in [
            "/manifest.json",
            "/asset-manifest.json",
            "/config.json",
            "/env.js",
            "/runtime-config.js",
            "/main.js",
            "/index.html",
            "/favicon.ico",
        ]:
            try:
                rr = c.get(path)
                result["pages"][path] = {
                    "status": rr.status_code,
                    "ctype": rr.headers.get("content-type"),
                    "len": len(rr.content),
                    "sample": rr.text[:300] if "json" in (rr.headers.get("content-type") or "") or path.endswith(".js") else None,
                }
            except Exception as exc:
                result["pages"][path] = {"error": str(exc)}

        # Download first few JS bundles for API string mining
        api_hits: list[str] = []
        for src in scripts:
            if not src.endswith((".js",)) and "chunk" not in src and "main" not in src and "app" not in src:
                continue
            url = src if src.startswith("http") else src
            try:
                rr = c.get(url)
            except Exception:
                continue
            name = Path(url.split("?")[0]).name or "bundle.js"
            path = ROOT / "logs" / f"coronation_{name[:80]}"
            try:
                path.write_bytes(rr.content)
            except Exception:
                pass
            text = rr.text
            for pat in [
                r"https?://[a-zA-Z0-9._:-]+(?:/api[^\"'\\s]*)?",
                r"/api/[a-zA-Z0-9_./-]+",
                r"auth/[a-zA-Z0-9_./-]+",
                r"login",
                r"graphql",
                r"wealth\.[a-zA-Z0-9.-]+",
                r"coronation\.[a-zA-Z0-9.-]+",
            ]:
                api_hits.extend(re.findall(pat, text, flags=re.I)[:50])
        # unique-ish
        uniq = []
        seen = set()
        for h in api_hits:
            if h.lower() in seen:
                continue
            seen.add(h.lower())
            uniq.append(h)
            if len(uniq) >= 200:
                break
        result["hints"] = uniq

    OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("Wrote", OUT)
    print("scripts", len(result["scripts"]))
    print("hints sample", result["hints"][:40])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
