#!/usr/bin/env python3
"""Retry Capital Bancorp TradePal login with multiple UserID candidates.

Env:
  CB_PASS (required)
  CB_USER_CANDIDATES — optional comma-separated UserIDs to try first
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
OUT = ROOT / "logs" / "capitalbancorp_login_attempts.json"
LOGIN = "https://www.capitalbancorpngonline.com/Bancorp_TradePal/login"


def candidates(password_hint_user: str) -> list[str]:
    env = [x.strip() for x in (os.environ.get("CB_USER_CANDIDATES") or "").split(",") if x.strip()]
    base = [
        password_hint_user,
        password_hint_user.split("@")[0] if "@" in password_hint_user else "",
        password_hint_user.upper(),
        password_hint_user.lower(),
        (password_hint_user.split("@")[0] if "@" in password_hint_user else "").upper(),
        (password_hint_user.split("@")[0] if "@" in password_hint_user else "").lower(),
        "user.name",
        "username",
        "name",
        "Doe",
        "JAMes",
        "DOE.JAMES",
    ]
    # common phone formats if provided
    phones = [
        os.environ.get("CB_PHONE", "").strip(),
        os.environ.get("CB_PHONE2", "").strip(),
    ]
    extras = [p for p in phones if p]
    # also accept CB_CSCS / CB_CHN / CB_CUST
    for key in ("CB_CSCS", "CB_CHN", "CB_CUST", "CB_USER"):
        v = (os.environ.get(key) or "").strip()
        if v:
            extras.append(v)

    out: list[str] = []
    seen: set[str] = set()
    for x in env + extras + base:
        if not x:
            continue
        if x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out


async def attempt(page, user: str, password: str) -> dict:
    await page.goto(LOGIN, wait_until="domcontentloaded", timeout=120000)
    await page.wait_for_selector('input[name="m_eBiz_Auth.CustAID"], input[placeholder="UserID"]', timeout=90000)
    user_sel = 'input[name="m_eBiz_Auth.CustAID"]'
    pass_sel = 'input[name="m_eBiz_Auth.CurrentPWD"]'
    await page.fill(user_sel, "")
    await page.fill(pass_sel, "")
    await page.fill(user_sel, user)
    await page.fill(pass_sel, password)
    await page.click('button[type="submit"]')
    await page.wait_for_timeout(3500)
    url = page.url
    text = await page.locator("body").inner_text()
    err = None
    m = re.search(r"Authentication Failed[:\s]*([^\n\r]+)", text, flags=re.I)
    if m:
        err = m.group(0).strip()
    still_login = "/login" in url.lower() and await page.locator(user_sel).count() > 0
    ok = (not still_login) and not err
    # sometimes success keeps a toast briefly
    if still_login and err:
        ok = False
    if not still_login:
        ok = True
    return {
        "user": user,
        "ok": ok,
        "url": url,
        "error": err,
        "body_snip": text[:500],
    }


async def main() -> int:
    password = os.environ.get("CB_PASS") or ""
    seed_user = (os.environ.get("CB_USER") or "user@example.com").strip()
    if not password:
        print("Set CB_PASS", file=sys.stderr)
        return 1

    users = candidates(seed_user)
    print("Trying", len(users), "UserID candidates", flush=True)
    attempts: list[dict] = []
    success = None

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
        for i, user in enumerate(users, 1):
            print(f"[{i}/{len(users)}] try UserID={user!r}", flush=True)
            try:
                result = await attempt(page, user, password)
            except Exception as exc:
                result = {"user": user, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
            attempts.append(result)
            print(" ->", "OK" if result.get("ok") else "FAIL", result.get("error") or result.get("url"), flush=True)
            if result.get("ok"):
                success = result
                # dump DOM for follow-up parsing
                (ROOT / "logs" / "capitalbancorp_login_success_dom.txt").write_text(
                    await page.locator("body").inner_text(),
                    encoding="utf-8",
                    errors="ignore",
                )
                await page.screenshot(path=str(ROOT / "logs" / "capitalbancorp_login_success.png"), full_page=True)
                break
        await browser.close()

    payload = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "success": bool(success),
        "successful_user": (success or {}).get("user"),
        "attempts": attempts,
    }
    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print("Wrote", OUT, "success=", bool(success), "user=", (success or {}).get("user"))
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
