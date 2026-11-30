"""Capital Bancorp TradePal (Blazor) observed surface — 2026-11-23."""

from __future__ import annotations

ORIGIN = "https://www.capitalbancorpngonline.com"
BASE_PATH = "/Bancorp_TradePal"
LOGIN_URL = f"{ORIGIN}{BASE_PATH}/login"
DASHBOARD_URL = f"{ORIGIN}{BASE_PATH}/dashboard"
APPROVED_DOMAINS: frozenset[str] = frozenset(
    {
        "www.capitalbancorpngonline.com",
        "capitalbancorpngonline.com",
    }
)

# HTML form fields observed after Blazor hydration
USER_INPUT = 'input[name="m_eBiz_Auth.CustAID"], input[placeholder="UserID"]'
PASS_INPUT = 'input[name="m_eBiz_Auth.CurrentPWD"], input[type="password"]'
LOGIN_BUTTON = 'button[type="submit"]:has-text("Login"), button:has-text("Login")'
ERROR_ALERT = ".alert-danger, .error-alert"

INTEGRATION_BLOCKERS = [
    "Portal is InfoWARE Blazor TradePal; login form POST uses m_eBiz_Auth.CustAID + CurrentPWD + antiforgery.",
    "Static httpx cannot see the antiforgery token until Blazor hydrates — login uses Playwright.",
    "TradePal UserID is a customer account id (not email).",
    "Portfolio sync scrapes the dashboard DOM (cash/holdings/summary). Empty portfolios are valid.",
    "Orders and deposit-fund pages are visible in the sidebar but not yet automated.",
]
