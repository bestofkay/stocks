#!/usr/bin/env python3
"""Probe CSL Wealthcare portal sign-in page and JS bundles for API hints."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "csl_discover.json"
BASE = "https://csl.portal.prod.mywealthcare.io"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def main() -> int:
    headers = {"User-Agent": UA, "Accept": "text/html,application/json,*/*"}
    result: dict = {"base": BASE, "pages": {}, "scripts": [], "hints": []}
    with httpx.Client(headers=headers, follow_redirects=True, timeout=90.0) as c:
        r = c.get(BASE + "/auth/signin")
        result["pages"]["/auth/signin"] = {
            "status": r.status_code,
            "url": str(r.url),
            "ctype": r.headers.get("content-type"),
            "len": len(r.text),
        }
        (ROOT / "logs" / "csl_signin.html").write_text(r.text, encoding="utf-8")
        scripts = re.findall(r"""src=["']([^"']+)["']""", r.text)
        result["scripts"] = scripts
        print("status", r.status_code, "url", r.url, "scripts", len(scripts))

        api_hits: list[str] = []
        chunk_queue = list(scripts)
        seen = set()
        while chunk_queue and len(seen) < 40:
            src = chunk_queue.pop(0)
            if src in seen:
                continue
            seen.add(src)
            url = src if src.startswith("http") else BASE + "/" + src.lstrip("/")
            try:
                rr = c.get(url)
            except Exception as exc:
                result.setdefault("script_errors", []).append({"src": src, "error": str(exc)})
                print("ERR", src, exc)
                continue
            name = Path(url.split("?")[0]).name or "bundle.js"
            path = ROOT / "logs" / f"csl_{name[:90]}"
            path.write_bytes(rr.content)
            text = rr.text
            print("JS", name, rr.status_code, len(text))
            for pat in [
                r"https?://[a-zA-Z0-9._:-]+(?:/[a-zA-Z0-9._~:/\-?#&=%]*)?",
                r"/api/[a-zA-Z0-9_./\-]+",
                r"[\"']/(?:auth|login|user|users|account|accounts|portfolio|portfolios|"
                r"holding|holdings|order|orders|wallet|market|markets|equity|equities|"
                r"fund|funds|trade|trades|instrument|instruments|security|securities|"
                r"position|positions|cash|balance|deposit|signin|sign-in|graphql)[a-zA-Z0-9_./\-]*[\"']",
                r"(?:baseURL|apiUrl|API_URL|graphql)[\"']?\s*[:=]\s*[\"'][^\"']+[\"']",
            ]:
                api_hits.extend(re.findall(pat, text, flags=re.I)[:200])
            for chunk in re.findall(r"""["']([^"']+\.js)["']""", text):
                if chunk.startswith("http") or chunk.startswith("/") or chunk.startswith("assets") or "chunk" in chunk:
                    if chunk not in seen:
                        chunk_queue.append(chunk)

        # unique preserve order
        uniq = []
        seen_h = set()
        for h in api_hits:
            if h not in seen_h:
                seen_h.add(h)
                uniq.append(h)
        result["hints"] = uniq[:500]
        result["script_files"] = sorted(seen)
        OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print("hints", len(uniq), "wrote", OUT)
        for h in uniq[:80]:
            print("HINT", h[:180])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
