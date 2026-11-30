"""Capital Express (app.capexng.com) observed BFF routes.

The SPA is a Next.js app on Vercel. Login and portfolio calls go to same-origin
``/api/*`` routes. Those routes proxy an upstream that, on 2026-11-23, returned
502 for login and every portfolio read (including a deliberately wrong password).
Field names below are taken from the client bundles, not from a live payload.
"""

from __future__ import annotations

APP_ORIGIN = "https://app.capexng.com"

APPROVED_DOMAINS: frozenset[str] = frozenset({"app.capexng.com"})

LOGIN = f"{APP_ORIGIN}/api/auth/login"  # POST {email, password}
CSRF = f"{APP_ORIGIN}/api/auth/csrf"
CREDENTIALS_CALLBACK = f"{APP_ORIGIN}/api/auth/callback/credentials"
LOGOUT = f"{APP_ORIGIN}/api/auth/logout"

PROFILE = f"{APP_ORIGIN}/api/accounts/profile/me"
DASHBOARD = f"{APP_ORIGIN}/api/accounts/dashboard"
CSCS_ACCOUNT = f"{APP_ORIGIN}/api/cscs/account"

MUTUAL_FUNDS = f"{APP_ORIGIN}/api/mutual-funds/funds"
MUTUAL_SUBSCRIPTIONS = f"{APP_ORIGIN}/api/mutual-funds/subscriptions"
MUTUAL_ORDERS = f"{APP_ORIGIN}/api/mutual-funds/orders"
MUTUAL_REDEMPTIONS = f"{APP_ORIGIN}/api/mutual-funds/redemptions"

IPOS = f"{APP_ORIGIN}/api/ipos"
IPO_SUBSCRIPTIONS = f"{APP_ORIGIN}/api/ipos/subscriptions"

WALLET_BANKS = f"{APP_ORIGIN}/api/wallet/banks"
WALLET_BANK_ACCOUNTS = f"{APP_ORIGIN}/api/wallet/bank-accounts"

INTEGRATION_BLOCKERS = [
    "No public API docs. Routes were read from the Capex SPA and confirmed by BFF path matches.",
    "On 2026-11-23 every /api call, including login with a wrong password, returned HTTP 502 "
    "from the Next.js proxy (upstream unavailable). Connector stays scaffolded until a live login succeeds.",
    "Equity/stock order routes were not present under the names the SPA navigation suggests. "
    "Stock holdings are read only if the dashboard payload includes them.",
    "Wallet bank accounts are the customer's payout bank, not a broker virtual account.",
]
