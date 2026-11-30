#!/usr/bin/env python3
"""Live Meritrade login + API discovery via Playwright network capture.

Credentials: MERIT_USER / MERIT_PASS
Writes redacted transcript to logs/meritrade_api_discover.json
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
OUT = ROOT / "logs" / "meritrade_api_discover.json"
BASE = "https://app.meritrade.com"

SECRET_KEYS = {
    "password",
    "passwd",
    "token",
    "access_token",
    "refresh_token",
    "authorization",
    "pin",
    "otp",
}


def redact(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if lk in SECRET_KEYS and isinstance(v, str) and v:
                out[k] = v[:12] + "...[REDACTED]" if lk not in {"password", "passwd", "pin", "otp"} else "[REDACTED]"
            elif lk == "authorization" and isinstance(v, str):
                out[k] = v[:20] + "...[REDACTED]"
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(x) for x in obj]
    if isinstance(obj, str) and len(obj) > 4000:
        return obj[:4000] + "...[TRUNCATED]"
    return obj


async def main() -> int:
    user = (os.environ.get("MERIT_USER") or "").strip()
    password = os.environ.get("MERIT_PASS") or ""
    if not user or not password:
        print("Set MERIT_USER and MERIT_PASS", file=sys.stderr)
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
                if not any(x in url for x in ("meritrade.com", "meristem", "api/")):
                    return
                if any(ext in url for ext in (".js", ".css", ".png", ".svg", ".woff", ".ico", ".map")):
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
                                if k.lower() in {"content-type", "set-cookie", "authorization", "x-request-id"}
                            }
                        ),
                        "response_body": redact(body),
                    }
                )
                print(f"{req.method} {resp.status} {url}", flush=True)
            except Exception as exc:
                print("resp handler error", exc, flush=True)

        page.on("response", lambda r: asyncio.create_task(on_response(r)))

        await page.goto(f"{BASE}/login", wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(1500)

        # Prefer accessible labels / placeholders
        user_box = page.get_by_placeholder(re.compile("email or username", re.I))
        pass_box = page.get_by_placeholder(re.compile("password", re.I))
        await user_box.fill(user)
        await pass_box.fill(password)
        await page.wait_for_timeout(300)

        login_btn = page.get_by_role("button", name=re.compile(r"^login$", re.I))
        # React may keep disabled until both fields dirty; force click if needed
        try:
            await login_btn.click(timeout=5000)
        except Exception:
            await login_btn.evaluate("el => el.removeAttribute('disabled') || el.click()")
            await login_btn.click(force=True)

        # Wait for authenticated navigation / API traffic
        for _ in range(40):
            await page.wait_for_timeout(1000)
            url = page.url
            if "/login" not in url:
                break
            # stop early if we already saw a successful auth-ish call
            if any(
                e.get("status") in {200, 201}
                and isinstance(e.get("url"), str)
                and any(x in e["url"].lower() for x in ("login", "auth", "session", "token"))
                for e in events
            ):
                # give portfolio calls a moment
                await page.wait_for_timeout(4000)
                break

        # Click around common nav labels if present
        for label in ("Portfolio", "Holdings", "Wallet", "Dashboard", "Markets", "Trade", "Account"):
            try:
                link = page.get_by_role("link", name=re.compile(label, re.I)).first
                if await link.count():
                    await link.click(timeout=2000)
                    await page.wait_for_timeout(2000)
            except Exception:
                pass
            try:
                btn = page.get_by_role("button", name=re.compile(label, re.I)).first
                if await btn.count():
                    await btn.click(timeout=2000)
                    await page.wait_for_timeout(2000)
            except Exception:
                pass

        final_url = page.url
        cookies = await context.cookies()
        await browser.close()

    payload = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "final_url": final_url,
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
