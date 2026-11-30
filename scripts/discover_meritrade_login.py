#!/usr/bin/env python3
"""Probe Meritrade (app.meritrade.com) login page + JS bundles for API hints."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "meritrade_discover.json"
BASE = "https://app.meritrade.com"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def main() -> int:
    headers = {"User-Agent": UA, "Accept": "text/html,application/json,*/*"}
    result: dict = {"base": BASE, "pages": {}, "scripts": [], "hints": []}
    with httpx.Client(base_url=BASE, headers=headers, follow_redirects=True, timeout=90.0) as c:
        r = c.get("/")
        result["pages"]["/"] = {
            "status": r.status_code,
            "url": str(r.url),
            "ctype": r.headers.get("content-type"),
            "len": len(r.text),
        }
        (ROOT / "logs" / "meritrade_home.html").write_text(r.text, encoding="utf-8")
        scripts = re.findall(r"""src=["']([^"']+)["']""", r.text)
        result["scripts"] = scripts

        api_hits: list[str] = []
        for src in scripts:
            url = src if src.startswith("http") else src
            try:
                rr = c.get(url)
            except Exception as exc:
                result.setdefault("script_errors", []).append({"src": src, "error": str(exc)})
                continue
            name = Path(url.split("?")[0]).name or "bundle.js"
            path = ROOT / "logs" / f"meritrade_{name[:80]}"
            path.write_bytes(rr.content)
            text = rr.text
            for pat in [
                r"https?://[a-zA-Z0-9._:-]+(?:/[a-zA-Z0-9._~:/\-?#&=%]*)?",
                r"/api/[a-zA-Z0-9_./\-]+",
                r"[\"']/(?:auth|login|user|users|account|accounts|portfolio|portfolios|"
                r"holding|holdings|order|orders|wallet|market|markets|equity|equities|"
                r"fund|funds|trade|trades|instrument|instruments|security|securities|"
                r"position|positions|cash|balance|deposit|nuban|vNuban)[a-zA-Z0-9_./\-]*[\"']",
                r"VITE_[A-Z0-9_]+",
                r"baseURL[\"']?\s*[:=]\s*[\"'][^\"']+[\"']",
                r"apiUrl[\"']?\s*[:=]\s*[\"'][^\"']+[\"']",
            ]:
                api_hits.extend(re.findall(pat, text, flags=re.I)[:120])

            # also pull dynamically imported chunks
            for chunk in re.findall(r"""["'](assets/[^"']+\.js)["']""", text)[:80]:
                if chunk in scripts:
                    continue
                try:
                    cr = c.get("/" + chunk.lstrip("/"))
                except Exception:
                    continue
                cname = Path(chunk).name
                (ROOT / "logs" / f"meritrade_{cname[:80]}").write_bytes(cr.content)
                for pat in [
                    r"https?://[a-zA-Z0-9._:-]+(?:/[a-zA-Z0-9._~:/\-?#&=%]*)?",
                    r"/api/[a-zA-Z0-9_./\-]+",
                    r"[\"']/(?:auth|login|user|users|account|accounts|portfolio|portfolios|"
                    r"holding|holdings|order|orders|wallet|market|markets|equity|equities|"
                    r"fund|funds|trade|trades|instrument|instruments|security|securities|"
                    r"position|positions|cash|balance|deposit|nuban|vNuban)[a-zA-Z0-9_./\-]*[\"']",
                ]:
                    api_hits.extend(re.findall(pat, cr.text, flags=re.I)[:80])

        uniq: list[str] = []
        seen: set[str] = set()
        for h in api_hits:
            key = h.lower()
            if key in seen:
                continue
            seen.add(key)
            uniq.append(h)
            if len(uniq) >= 400:
                break
        result["hints"] = uniq

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("Wrote", OUT)
    print("scripts", len(result["scripts"]))
    print("hints sample:")
    for h in result["hints"][:60]:
        print(" ", h)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
