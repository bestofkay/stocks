"""Meritrade observed API surface (live session 2026-11-23).

Web app https://app.meritrade.com (Vite/React) calls
``https://api.meritrade.com/api/v1`` with ``Authorization: Bearer <token>``,
``channel: web``, and a fixed ``X-Registration-Key`` shipped in the SPA bundle.
"""

from __future__ import annotations

APP_ORIGIN = "https://app.meritrade.com"
API_BASE = "https://api.meritrade.com/api/v1"

APPROVED_DOMAINS: frozenset[str] = frozenset(
    {
        "app.meritrade.com",
        "api.meritrade.com",
    }
)

# Fixed client registration key observed in the SPA axios interceptor.
REGISTRATION_KEY = "LbuEbcGXr7qAKICGpEqGs8nrQweMuVmPXRNhLlNPuV9mvj5YBebgPbNUP0vwGmfD"

LOGIN = f"{API_BASE}/login"  # POST {email, password} — email field accepts username
# SPA posts /auth/refresh-token with Bearer <refresh_token>; live probes returned 404
# (2026-11-23). Connector re-authenticates with password when the access token expires.
REFRESH = f"{API_BASE}/auth/refresh-token"
PROFILE = f"{API_BASE}/user/profile"
PORTFOLIO = f"{API_BASE}/user/portfolio"
SECURITIES = f"{API_BASE}/securities"
ORDER_TERMS = f"{API_BASE}/user/trade/order/terms"
ORDER_VALIDATE = f"{API_BASE}/user/trade/order/validate"
ORDER_SUBMIT = f"{API_BASE}/user/trade/order/submit"
ORDER_LIST = f"{API_BASE}/user/trade/order/list"
ORDER_CANCEL = f"{API_BASE}/user/trade/order/cancel"

DEFAULT_MARKET = "NGX"

INTEGRATION_BLOCKERS = [
    "No public API docs; endpoints observed from an authorized Meritrade web session.",
    "Access tokens expire in ~1 hour; SPA refresh route returned 404 during discovery — "
    "connector falls back to password login.",
    "Order body uses cash_account_id set to portfolio_id (SPA behaviour).",
    "Trading PIN may be required once the user enables one (user_has_pin).",
]


def holdings(portfolio_id: int | str) -> str:
    return f"{API_BASE}/user/portfolio/holdings/{portfolio_id}"


def balance(portfolio_id: int | str) -> str:
    return f"{API_BASE}/user/balance/{portfolio_id}"


def available_balance(portfolio_id: int | str) -> str:
    return f"{API_BASE}/user/available-balance/{portfolio_id}"


def wallet_account(portfolio_id: int | str) -> str:
    """Virtual funding account (Paystack-Titan VNUBAN). Path uses portfolio_id."""
    return f"{API_BASE}/user/wallet/account/{portfolio_id}"
