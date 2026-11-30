#!/usr/bin/env python3
"""Headed Playwright capture for Capital Bancorp TradePal (Blazor)."""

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
OUT = ROOT / "logs" / "capitalbancorp_headed_discover.json"
BASE = "https://www.capitalbancorpngonline.com/Bancorp_TradePal/"


def redact(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if lk in {"password", "authorization", "token", "access_token", "cookie"} and isinstance(v, str) and v:
                out[k] = "[REDACTED]" if lk == "password" else v[:16] + "...[REDACTED]"
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(x) for x in obj]
    if isinstance(obj, str) and len(obj) > 3000:
        return obj[:3000] + "...[TRUNC]"
    return obj


async def main() -> int:
    user = (os.environ.get("CB_USER") or "").strip()
    password = os.environ.get("CB_PASS") or ""
    if not user or not password:
        print("Set CB_USER and CB_PASS", file=sys.stderr)
        return 1

    events: list[dict] = []
    ws_frames: list[dict] = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, slow_mo=100)
        context = await browser.new_context(viewport={"width": 1400, "height": 900})
        page = await context.new_page()

        def on_ws(ws):
            print("WS", ws.url, flush=True)

            def on_frame(payload: str):
                if len(payload) > 5000:
                    payload = payload[:5000] + "...[TRUNC]"
                # skip huge binary-ish noise
                if "password" in payload.lower():
                    payload = re.sub(r"(?i)password[^,]{0,80}", "password:[REDACTED]", payload)
                ws_frames.append({"url": ws.url, "payload": payload[:2000]})
                if any(x in payload.lower() for x in ("login", "portfolio", "holding", "account", "token", "auth")):
                    print("WS frame hint", payload[:180].replace("\n", " "), flush=True)

            ws.on("framereceived", lambda payload: on_frame(payload if isinstance(payload, str) else str(payload)))
            ws.on("framesent", lambda payload: on_frame(payload if isinstance(payload, str) else str(payload)))

        page.on("websocket", on_ws)

        async def on_response(resp):
            url = resp.url
            if "capitalbancorp" not in url.lower():
                return
            if any(ext in url.lower() for ext in (".css", ".png", ".jpg", ".svg", ".woff", ".ico", ".otf", ".gif")):
                return
            body = None
            try:
                if "json" in (resp.headers.get("content-type") or ""):
                    body = await resp.json()
                elif resp.request.resource_type in {"xhr", "fetch"}:
                    body = (await resp.text())[:1500]
            except Exception:
                body = None
            events.append(
                {
                    "method": resp.request.method,
                    "url": url,
                    "status": resp.status,
                    "type": resp.request.resource_type,
                    "body": redact(body),
                }
            )
            print(f"{resp.request.method} {resp.status} {url[:140]}", flush=True)

        page.on("response", lambda r: asyncio.create_task(on_response(r)))

        await page.goto(BASE, wait_until="domcontentloaded", timeout=120000)
        # wait for Blazor to render inputs
        try:
            await page.wait_for_selector("input", timeout=90000)
        except Exception:
            print("no input after 90s; dumping body", flush=True)
            (ROOT / "logs" / "capitalbancorp_headed_fail.txt").write_text(
                await page.content(), encoding="utf-8", errors="ignore"
            )
            await page.screenshot(path=str(ROOT / "logs" / "capitalbancorp_headed_fail.png"), full_page=True)
            await browser.close()
            OUT.write_text(json.dumps({"ok": False, "events": events, "ws": ws_frames[:50]}, indent=2), encoding="utf-8")
            return 1

        await page.wait_for_timeout(2000)
        await page.screenshot(path=str(ROOT / "logs" / "capitalbancorp_login.png"))
        inputs = page.locator("input:visible")
        print("visible inputs", await inputs.count())
        # fill first email-like and password
        pw = page.locator('input[type="password"]').first
        # username often text/email
        user_box = page.locator('input[type="email"], input[type="text"], input:not([type])').first
        await user_box.fill(user)
        await pw.fill(password)
        btn = page.get_by_role("button", name=re.compile(r"login|sign in", re.I)).first
        if await btn.count():
            await btn.click()
        else:
            await page.locator("button").filter(has_text=re.compile(r"login|sign in", re.I)).first.click()

        for i in range(40):
            await page.wait_for_timeout(1000)
            txt = await page.locator("body").inner_text()
            if any(x in txt.lower() for x in ("portfolio", "logout", "sign out", "holdings", "dashboard", "welcome")):
                print("post-login detected at", i, flush=True)
                break

        await page.screenshot(path=str(ROOT / "logs" / "capitalbancorp_after.png"), full_page=True)
        (ROOT / "logs" / "capitalbancorp_after_dom.txt").write_text(
            await page.locator("body").inner_text(), encoding="utf-8", errors="ignore"
        )

        for label in ("Portfolio", "Holdings", "Accounts", "Trade", "Market", "Orders", "Cash", "Statement"):
            try:
                loc = page.get_by_text(re.compile(rf"^{label}$", re.I)).first
                if await loc.count():
                    await loc.click(timeout=2000)
                    await page.wait_for_timeout(2500)
            except Exception:
                pass

        payload = {
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "final_url": page.url,
            "events": events,
            "ws_frames": ws_frames[:200],
            "cookies": [c.get("name") for c in await context.cookies()],
        }
        await browser.close()

    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print("Wrote", OUT, "events", len(events), "ws", len(ws_frames))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
