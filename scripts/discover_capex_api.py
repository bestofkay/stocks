#!/usr/bin/env python3
"""Live Capex NG login + API discovery via Playwright network capture.

Credentials: CAPEX_USER / CAPEX_PASS
Writes redacted transcript to logs/capex_api_discover.json
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "capex_api_discover.json"
BASE = "https://app.capexng.com"

SECRET_KEYS = {
    "password",
    "passwd",
    "token",
    "access_token",
    "refresh_token",
    "authorization",
    "pin",
    "otp",
    "id_token",
    "accessToken",
    "refreshToken",
}


def redact(obj, depth=0):
    if depth > 12:
        return "[DEPTH]"
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if lk in {s.lower() for s in SECRET_KEYS} and isinstance(v, str) and v:
                if lk in {"password", "passwd", "pin", "otp"}:
                    out[k] = "[REDACTED]"
                else:
                    out[k] = v[:8] + "...[REDACTED]"
            else:
                out[k] = redact(v, depth + 1)
        return out
    if isinstance(obj, list):
        return [redact(x, depth + 1) for x in obj[:80]]
    if isinstance(obj, str) and len(obj) > 4000:
        return obj[:4000] + "...[TRUNCATED]"
    return obj


async def main() -> int:
    user = (os.environ.get("CAPEX_USER") or "").strip()
    password = os.environ.get("CAPEX_PASS") or ""
    if not user or not password:
        print("Set CAPEX_USER and CAPEX_PASS", file=sys.stderr)
        return 1

    events: list[dict] = []

    def maybe_json(text: str):
        try:
            return json.loads(text)
        except Exception:
            return text[:2000] if text else None

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": 1280, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
            ),
        )
        page = await context.new_page()

        async def on_response(resp):
            try:
                req = resp.request
                url = resp.url
                if any(ext in url.split("?")[0] for ext in (".js", ".css", ".png", ".svg", ".woff", ".ico", ".map", ".jpg", ".webp")):
                    return
                if "capex" not in url and "capitalexpress" not in url and "/api" not in url:
                    # still keep non-static cross-origin API-looking calls
                    host = url.split("/")[2] if "://" in url else ""
                    if host.endswith("capexng.com") or "api" in host:
                        pass
                    else:
                        return
                body = None
                try:
                    body = maybe_json(await resp.text())
                except Exception:
                    body = None
                post = None
                if req.post_data:
                    post = maybe_json(req.post_data)
                events.append(
                    {
                        "method": req.method,
                        "url": url,
                        "status": resp.status,
                        "request_headers": redact(dict(req.headers)),
                        "request_body": redact(post),
                        "response_headers": redact(
                            {
                                k: v
                                for k, v in resp.headers.items()
                                if k.lower()
                                in {
                                    "content-type",
                                    "set-cookie",
                                    "authorization",
                                    "x-request-id",
                                }
                            }
                        ),
                        "response_body": redact(body),
                    }
                )
                print(f"{req.method} {resp.status} {url}", flush=True)
            except Exception as exc:
                print("resp handler error", exc, flush=True)

        page.on("response", lambda r: asyncio.create_task(on_response(r)))

        await page.goto(f"{BASE}/auth/signin", wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(1500)

        email = page.get_by_placeholder(re.compile("example.com", re.I))
        if await email.count() == 0:
            email = page.locator("input[type='email'], input[name='email']").first
        pwd = page.locator("input[type='password']").first
        await email.fill(user)
        await pwd.fill(password)
        await page.wait_for_timeout(400)

        login_btn = page.get_by_role("button", name=re.compile(r"^login$", re.I))
        try:
            await login_btn.click(timeout=8000)
        except Exception:
            await login_btn.click(force=True)

        for _ in range(30):
            await page.wait_for_timeout(1000)
            if "/auth/signin" not in page.url and "/auth/login" not in page.url:
                break

        await page.wait_for_timeout(4000)

        # Walk likely portfolio surfaces
        for label in (
            "Portfolio",
            "Holdings",
            "Dashboard",
            "Funds",
            "Mutual",
            "Wallet",
            "Account",
            "Securities",
            "Trade",
            "CSCS",
            "Invest",
            "Transactions",
        ):
            try:
                link = page.get_by_role("link", name=re.compile(label, re.I)).first
                if await link.count():
                    await link.click(timeout=2500)
                    await page.wait_for_timeout(2000)
            except Exception:
                pass
            try:
                btn = page.get_by_role("button", name=re.compile(label, re.I)).first
                if await btn.count():
                    await btn.click(timeout=2500)
                    await page.wait_for_timeout(1500)
            except Exception:
                pass

        # Also visit common routes directly
        for path in (
            "/dashboard",
            "/portfolio",
            "/holdings",
            "/funds",
            "/wallet",
            "/account",
            "/transactions",
            "/invest",
            "/securities",
        ):
            try:
                await page.goto(BASE + path, wait_until="domcontentloaded", timeout=20000)
                await page.wait_for_timeout(2000)
            except Exception as exc:
                print("nav fail", path, exc, flush=True)

        final_url = page.url
        title = await page.title()
        body_text = ""
        try:
            body_text = (await page.inner_text("body"))[:1500]
        except Exception:
            pass
        cookies = await context.cookies()
        await browser.close()

    payload = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "final_url": final_url,
        "title": title,
        "body_excerpt": body_text,
        "cookie_names": [c.get("name") for c in cookies],
        "events": events,
        "api_hosts": sorted(
            {
                re.sub(r"^https?://", "", e["url"]).split("/")[0]
                for e in events
                if isinstance(e.get("url"), str) and e["url"].startswith("http")
            }
        ),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print("Wrote", OUT, "events=", len(events), "final_url=", final_url)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
