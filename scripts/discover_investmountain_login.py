#!/usr/bin/env python3
"""Probe InvestMountain portal for login + API hints."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "investmountain_discover.json"
BASE = "https://investmountain.com"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def main() -> int:
    result: dict = {"base": BASE, "pages": {}, "scripts": [], "hints": []}
    headers = {"User-Agent": UA, "Accept": "text/html,application/json,*/*"}
    with httpx.Client(headers=headers, follow_redirects=True, timeout=60.0) as c:
        for path in (
            "/",
            "/app",
            "/app/dashboard",
            "/app/login",
            "/login",
            "/signin",
            "/auth/login",
            "/auth/signin",
        ):
            try:
                r = c.get(BASE + path)
            except Exception as exc:
                result["pages"][path] = {"error": str(exc)}
                continue
            title_m = re.search(r"<title>([^<]+)</title>", r.text, re.I)
            result["pages"][path] = {
                "status": r.status_code,
                "url": str(r.url),
                "ctype": r.headers.get("content-type"),
                "len": len(r.text),
                "title": title_m.group(1).strip() if title_m else None,
            }
            print(path, r.status_code, r.url, len(r.text), result["pages"][path]["title"])
            if "login" in str(r.url).lower() or path in ("/", "/app/dashboard", "/app/login"):
                (ROOT / "logs" / f"investmountain_{path.strip('/').replace('/', '_') or 'root'}.html").write_text(
                    r.text, encoding="utf-8"
                )
                scripts = re.findall(r"""src=["']([^"']+)["']""", r.text)
                if scripts:
                    result["scripts"] = scripts

        scripts = result.get("scripts") or []
        api_hits: list[str] = []
        chunk_queue = list(scripts)
        seen: set[str] = set()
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
                continue
            name = Path(url.split("?")[0]).name or "bundle.js"
            (ROOT / "logs" / f"im_{name[:90]}").write_bytes(rr.content)
            text = rr.text
            print("JS", name, rr.status_code, len(text))
            for pat in [
                r"https?://[a-zA-Z0-9._:-]+(?:/[a-zA-Z0-9._~:/\-?#&=%]*)?",
                r"/api/[a-zA-Z0-9_./\-]+",
                r"[\"']/(?:auth|login|user|account|portfolio|holding|order|wallet|market|"
                r"position|cash|balance|deposit|signin|graphql|trpc|v1|v2)[a-zA-Z0-9_./\-]*[\"']",
                r"(?:baseURL|apiUrl|API_URL|NEXT_PUBLIC_[A-Z0-9_]+)[\"']?\s*[:=]\s*[\"'][^\"']+[\"']",
            ]:
                api_hits.extend(re.findall(pat, text, flags=re.I)[:200])
            for chunk in re.findall(r"""["']([^"']+\.js)["']""", text):
                if chunk.startswith("http") or chunk.startswith("/") or "chunk" in chunk or chunk.startswith("assets"):
                    if chunk not in seen:
                        chunk_queue.append(chunk)

        uniq = []
        seen_h: set[str] = set()
        for h in api_hits:
            if h not in seen_h:
                seen_h.add(h)
                uniq.append(h)
        result["hints"] = uniq[:400]
        OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print("hints", len(uniq), "wrote", OUT)
        for h in uniq[:80]:
            print("HINT", h[:200])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
