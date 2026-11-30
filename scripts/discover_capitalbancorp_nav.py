#!/usr/bin/env python3
"""Click TradePal sidebar/nav after login and dump page text."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "capitalbancorp_nav_discover.json"
LOGIN = "https://www.capitalbancorpngonline.com/Bancorp_TradePal/login"


async def main() -> int:
    user = (os.environ.get("CB_USER") or "").strip()
    password = os.environ.get("CB_PASS") or ""
    if not user or not password:
        print("Set CB_USER CB_PASS", file=sys.stderr)
        return 1

    pages: dict[str, object] = {}
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await (await browser.new_context(viewport={"width": 1440, "height": 1000})).new_page()
        await page.goto(LOGIN, wait_until="domcontentloaded", timeout=120000)
        await page.wait_for_selector('input[name="m_eBiz_Auth.CustAID"]', timeout=90000)
        await page.fill('input[name="m_eBiz_Auth.CustAID"]', user)
        await page.fill('input[name="m_eBiz_Auth.CurrentPWD"]', password)
        await page.click('button[type="submit"]')
        await page.wait_for_url("**/dashboard**", timeout=90000)
        await page.wait_for_timeout(3000)
        pages["dashboard"] = await page.locator("body").inner_text()

        # Expand/hover sidebar icons via title/aria-label/href
        selectors = [
            "a[href*='trade' i]",
            "a[href*='portfolio' i]",
            "a[href*='wallet' i]",
            "a[href*='fund' i]",
            "a[href*='pay' i]",
            "a[href*='order' i]",
            "a[href*='statement' i]",
            "a[href*='profile' i]",
            "a[title*='Trade' i]",
            "a[title*='Wallet' i]",
            "a[title*='Portfolio' i]",
            "a[title*='Pay' i]",
            "text=Pay with Bank",
            "text=Trade Pro",
            "text=Trade Wizard",
            "text=Basic Info",
        ]
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if not await loc.count():
                    continue
                await loc.click(timeout=4000, force=True)
                await page.wait_for_timeout(3500)
                key = f"{sel}_{page.url.split('/')[-1] or 'root'}"
                pages[key] = {
                    "url": page.url,
                    "text": (await page.locator("body").inner_text())[:5000],
                }
                safe = "".join(ch if ch.isalnum() else "_" for ch in key)[:80]
                await page.screenshot(path=str(ROOT / "logs" / f"capitalbancorp_nav_{safe}.png"), full_page=True)
                print("opened", sel, page.url, flush=True)
                # return dashboard between hops
                if "/dashboard" not in page.url.lower():
                    await page.goto(
                        "https://www.capitalbancorpngonline.com/Bancorp_TradePal/dashboard",
                        wait_until="domcontentloaded",
                        timeout=60000,
                    )
                    await page.wait_for_timeout(2000)
            except Exception as exc:
                print("fail", sel, exc, flush=True)

        # dump all hrefs
        hrefs = await page.eval_on_selector_all(
            "a[href]",
            "els => els.map(e => ({href:e.getAttribute('href'), text:(e.innerText||'').trim().slice(0,80), title:e.getAttribute('title')}))",
        )
        pages["hrefs"] = hrefs
        await browser.close()

    OUT.write_text(
        json.dumps({"recorded_at": datetime.now(timezone.utc).isoformat(), "pages": pages}, indent=2),
        encoding="utf-8",
    )
    print("Wrote", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
