#!/usr/bin/env python3
"""Live Capital Bancorp TradePal login + API discovery via Playwright.

Credentials: CB_USER / CB_PASS
Writes redacted transcript to logs/capitalbancorp_api_discover.json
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
OUT = ROOT / "logs" / "capitalbancorp_api_discover.json"
BASE = "https://www.capitalbancorpngonline.com/Bancorp_TradePal/"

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
                out[k] = (
                    "[REDACTED]"
                    if lk in {"password", "passwd", "pin", "otp"}
                    else v[:12] + "...[REDACTED]"
                )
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
    user = (os.environ.get("CB_USER") or "").strip()
    password = os.environ.get("CB_PASS") or ""
    if not user or not password:
        print("Set CB_USER and CB_PASS", file=sys.stderr)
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
            viewport={"width": 1400, "height": 900},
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
                if "capitalbancorp" not in url.lower() and "infoware" not in url.lower():
                    return
                # keep interesting traffic; drop static assets
                if any(ext in url.lower() for ext in (".css", ".png", ".jpg", ".svg", ".woff", ".ico", ".map", ".gif")):
                    return
                ctype = (resp.headers.get("content-type") or "").lower()
                body = None
                if "json" in ctype or "text" in ctype or "javascript" in ctype or not ctype:
                    try:
                        text = await resp.text()
                        body = maybe_json(text)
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
                        "resource_type": req.resource_type,
                        "request_headers": redact(
                            {
                                k: v
                                for k, v in req.headers.items()
                                if k.lower()
                                in {
                                    "content-type",
                                    "authorization",
                                    "cookie",
                                    "requestverificationtoken",
                                    "x-requested-with",
                                }
                            }
                        ),
                        "request_body": redact(post),
                        "response_headers": redact(
                            {
                                k: v
                                for k, v in resp.headers.items()
                                if k.lower() in {"content-type", "set-cookie", "location"}
                            }
                        ),
                        "response_body": redact(body) if not (isinstance(body, str) and body.startswith("<!DOCTYPE")) else f"<html len={len(body)}>",
                    }
                )
                print(f"{req.method} {resp.status} {url[:160]}", flush=True)
            except Exception as exc:
                print("resp handler error", exc, flush=True)

        page.on("response", lambda r: asyncio.create_task(on_response(r)))

        await page.goto(BASE, wait_until="networkidle", timeout=120000)
        await page.wait_for_timeout(3000)
        # dump login DOM text for selectors
        try:
            (ROOT / "logs" / "capitalbancorp_login_dom.txt").write_text(
                await page.locator("body").inner_text(timeout=5000),
                encoding="utf-8",
                errors="ignore",
            )
        except Exception:
            pass

        # Fill login — try common labels/placeholders
        filled = False
        for user_sel, pass_sel in [
            ('input[type="email"]', 'input[type="password"]'),
            ('input[placeholder*="mail" i]', 'input[type="password"]'),
            ('input[placeholder*="user" i]', 'input[type="password"]'),
            ("text=Email >> xpath=ancestor::div[1]//input", 'input[type="password"]'),
        ]:
            try:
                u = page.locator(user_sel).first
                pw = page.locator(pass_sel).first
                if await u.count() and await pw.count():
                    await u.fill(user)
                    await pw.fill(password)
                    filled = True
                    break
            except Exception:
                continue
        if not filled:
            # fallback: first two text-ish inputs
            inputs = page.locator("input:visible")
            n = await inputs.count()
            print("visible inputs", n)
            if n >= 2:
                await inputs.nth(0).fill(user)
                await inputs.nth(1).fill(password)
                filled = True

        # click login
        for name in (r"^login$", r"^sign in$", r"^log in$"):
            btn = page.get_by_role("button", name=re.compile(name, re.I))
            if await btn.count():
                try:
                    await btn.first.click(timeout=5000)
                    break
                except Exception:
                    await btn.first.click(force=True)
                    break
        else:
            # any button containing Login
            btn = page.locator("button:has-text('Login'), button:has-text('Sign In')").first
            if await btn.count():
                await btn.click(force=True)

        # wait for post-login
        for _ in range(45):
            await page.wait_for_timeout(1000)
            text = ""
            try:
                text = await page.locator("body").inner_text(timeout=2000)
            except Exception:
                pass
            if any(x in text.lower() for x in ("portfolio", "holdings", "dashboard", "logout", "sign out", "wallet", "cash")):
                break

        # click around
        for label in ("Portfolio", "Holdings", "Wallet", "Dashboard", "Accounts", "Trade", "Market", "Orders", "Statements"):
            try:
                loc = page.get_by_role("link", name=re.compile(label, re.I)).first
                if await loc.count():
                    await loc.click(timeout=2000)
                    await page.wait_for_timeout(2500)
                    continue
            except Exception:
                pass
            try:
                loc = page.get_by_text(re.compile(rf"^{label}$", re.I)).first
                if await loc.count():
                    await loc.click(timeout=2000)
                    await page.wait_for_timeout(2500)
            except Exception:
                pass

        try:
            (ROOT / "logs" / "capitalbancorp_after_login_dom.txt").write_text(
                await page.locator("body").inner_text(timeout=5000),
                encoding="utf-8",
                errors="ignore",
            )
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
