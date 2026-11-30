#!/usr/bin/env python3
"""Probe Capex NG (app.capexng.com) homepage + JS bundles for API hints."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "logs"
OUT = LOGS / "capex_discover.json"
BASE = "https://app.capexng.com"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)

URL_RE = re.compile(r"https?://[a-zA-Z0-9._:-]+(?:/[a-zA-Z0-9_./?&=%-]*)?")
PATH_RE = re.compile(r"""["'](/api/[^"'\\]+)["']""")
HINT_RE = re.compile(
    r"(signin|sign-in|login|auth|portfolio|holding|wallet|cscs|mutual|order|graphql|NEXT_PUBLIC)",
    re.I,
)


def main() -> int:
    LOGS.mkdir(exist_ok=True)
    result: dict = {"base": BASE, "scripts": []}
    headers = {"User-Agent": UA, "Accept": "text/html,application/json,*/*"}
    with httpx.Client(base_url=BASE, headers=headers, follow_redirects=True, timeout=90.0) as c:
        r = c.get("/")
        html = r.text
        (LOGS / "capex_home.html").write_text(html, encoding="utf-8")
        scripts = re.findall(r'src="([^"]+\.js)"', html)
        print("status", r.status_code, "final", r.url, "scripts", len(scripts))
        interesting_files = []
        for src in scripts:
            url = src if src.startswith("http") else src
            try:
                rr = c.get(url)
            except Exception as exc:
                print("fail", url, exc)
                continue
            text = rr.text
            name = src.split("/")[-1].split("?")[0]
            urls = sorted(
                {
                    u
                    for u in URL_RE.findall(text)
                    if not any(
                        x in u
                        for x in (
                            ".js",
                            ".css",
                            "w3.org",
                            "schema.org",
                            "googleapis",
                            "gstatic",
                            "nextjs",
                        )
                    )
                }
            )
            paths = sorted(set(PATH_RE.findall(text)))
            hints = sorted(set(HINT_RE.findall(text)))[:40]
            entry = {
                "name": name,
                "bytes": len(text),
                "urls": urls[:60],
                "paths": paths[:80],
                "hints": hints,
            }
            result["scripts"].append(entry)
            print(name, "bytes", len(text), "urls", len(urls), "paths", len(paths), "hints", hints[:8])
            if urls or paths or any(h.lower() in {"login", "signin", "auth", "portfolio"} for h in hints):
                (LOGS / f"capex_{name}").write_text(text, encoding="utf-8")
                interesting_files.append(name)
                for u in urls[:20]:
                    print("  URL", u)
                for p in paths[:20]:
                    print("  PATH", p)
        result["saved"] = interesting_files
    OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("Wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
