#!/usr/bin/env python3
"""Authenticated Capital Bancorp TradePal discovery (DOM + network JSON).

Credentials: CB_USER / CB_PASS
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
OUT = ROOT / "logs" / "capitalbancorp_authed_discover.json"
LOGIN = "https://www.capitalbancorpngonline.com/Bancorp_TradePal/login"


def redact(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if lk in {"password", "token", "authorization", "cookie"} and isinstance(v, str) and v:
                out[k] = "[REDACTED]" if lk == "password" else v[:16] + "...[REDACTED]"
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(x) for x in obj[:80]]
    if isinstance(obj, str) and len(obj) > 4000:
        return obj[:4000] + "...[TRUNC]"
    return obj


async def main() -> int:
    user = (os.environ.get("CB_USER") or "").strip()
    password = os.environ.get("CB_PASS") or ""
    if not user or not password:
        print("Set CB_USER and CB_PASS", file=sys.stderr)
        return 1

    events: list[dict] = []
    pages: dict[str, str] = {}

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": 1440, "height": 1000},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
            ),
        )
        page = await context.new_page()

        async def on_response(resp):
            try:
                url = resp.url
                if "capitalbancorp" not in url.lower():
                    return
                if any(x in url.lower() for x in (".css", ".png", ".jpg", ".svg", ".woff", ".ico", ".gif", ".otf", ".js")):
                    # keep interesting API-ish js? skip
                    if not any(k in url.lower() for k in ("/api/", "holding", "portfolio", "account", "trade", "order", "cash", "wallet")):
                        return
                ctype = (resp.headers.get("content-type") or "").lower()
                body = None
                if "json" in ctype or resp.request.resource_type in {"xhr", "fetch"}:
                    try:
                        body = await resp.json()
                    except Exception:
                        try:
                            body = (await resp.text())[:2000]
                        except Exception:
                            body = None
                if body is None and resp.request.method == "GET" and "text/html" in ctype:
                    return
                events.append(
                    {
                        "method": resp.request.method,
                        "url": url,
                        "status": resp.status,
                        "type": resp.request.resource_type,
                        "body": redact(body),
                    }
                )
                print(f"{resp.request.method} {resp.status} {url[:160]}", flush=True)
            except Exception as exc:
                print("resp err", exc, flush=True)

        page.on("response", lambda r: asyncio.create_task(on_response(r)))

        await page.goto(LOGIN, wait_until="domcontentloaded", timeout=120000)
        await page.wait_for_selector('input[name="m_eBiz_Auth.CustAID"]', timeout=90000)
        await page.fill('input[name="m_eBiz_Auth.CustAID"]', user)
        await page.fill('input[name="m_eBiz_Auth.CurrentPWD"]', password)
        await page.click('button[type="submit"]')
        await page.wait_for_timeout(5000)
        pages["after_login"] = await page.locator("body").inner_text()
        await page.screenshot(path=str(ROOT / "logs" / "capitalbancorp_authed_home.png"), full_page=True)
        print("URL", page.url, flush=True)

        # Collect nav labels
        links = []
        for loc in await page.locator("a, button, .nav-link, .sidebar a, .menu a").all():
            try:
                t = (await loc.inner_text()).strip()
                if t and len(t) < 60:
                    links.append(t)
            except Exception:
                pass
        pages["nav_labels"] = "\n".join(sorted(set(links))[:120])

        for label in (
            "Dashboard",
            "Home",
            "Portfolio",
            "Holdings",
            "My Portfolio",
            "Accounts",
            "Cash",
            "Wallet",
            "Statement",
            "Trade",
            "Orders",
            "Market",
            "Profile",
            "Fund",
            "Deposit",
        ):
            try:
                loc = page.get_by_role("link", name=re.compile(rf"^{re.escape(label)}$", re.I)).first
                if not await loc.count():
                    loc = page.get_by_text(re.compile(rf"^{re.escape(label)}$", re.I)).first
                if await loc.count():
                    await loc.click(timeout=3000)
                    await page.wait_for_timeout(3500)
                    key = f"page_{label.lower().replace(' ', '_')}"
                    pages[key] = await page.locator("body").inner_text()
                    await page.screenshot(
                        path=str(ROOT / "logs" / f"capitalbancorp_{key}.png"),
                        full_page=True,
                    )
                    print("opened", label, page.url, flush=True)
            except Exception as exc:
                print("nav fail", label, exc, flush=True)

        # Try common routes directly
        for path in (
            "/Dashboard",
            "/Home",
            "/Portfolio",
            "/Holdings",
            "/MyPortfolio",
            "/Accounts",
            "/Trade",
            "/Orders",
            "/Statement",
            "/Cash",
            "/Wallet",
            "/FundAccount",
            "/Customer/Portfolio",
            "/CustInfo/PortfolioHoldings",
        ):
            url = "https://www.capitalbancorpngonline.com/Bancorp_TradePal" + path
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(2500)
                pages[f"route_{path.strip('/').replace('/', '_') or 'root'}"] = (
                    await page.locator("body").inner_text()
                )[:5000]
                print("route", path, page.url, flush=True)
            except Exception as exc:
                print("route fail", path, exc, flush=True)

        await browser.close()

    payload = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "events": events,
        "pages": {k: (v[:6000] if isinstance(v, str) else v) for k, v in pages.items()},
        "api_urls": sorted({e["url"] for e in events if isinstance(e.get("url"), str)}),
    }
    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print("Wrote", OUT, "events", len(events))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
