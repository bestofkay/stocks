"""Coronation Wealth Hub observed API surface (live session 2026-11-16).

Web app https://wealth.coronation.ng (Next.js) calls same-origin ``/api/*``.
Auth is a cookie named ``access_token`` (not Bearer). Most JSON bodies wrap
sensitive payloads as ``{encrypted: true, payload: "<b64>"}`` decrypted
client-side with AES-GCM (fixed key observed in the layout bundle).
"""

from __future__ import annotations

BASE = "https://wealth.coronation.ng"

APPROVED_DOMAINS: frozenset[str] = frozenset({"wealth.coronation.ng"})

# AES-GCM key (base64) shipped in the web client layout chunk.
AES_GCM_KEY_B64 = "24av7LMhnTPv2g8L7NmCS7dpG5+0MJupg7nTcbzbtss="

SIGN_IN = "/api/auth/sign-in"  # POST {email, password} -> data.{token,refresh_token,expires_in}
REFRESH = "/api/auth/refresh"  # POST {token: refresh_token} -> data.{token,...}
PROFILE = "/api/user/profile"
PORTFOLIO_BALANCE = "/api/portfolio/balance"
PORTFOLIO_FULL = "/api/portfolio/full"
EQUITIES_BALANCE = "/api/equities/balance"
EQUITIES_BANK_DETAILS = "/api/equities/fund/bank-details"
EQUITIES_EXPLORE = "/api/equities/explore"
EQUITIES_STOCK_DETAILS = "/api/equities/stock-details"  # POST {symbol}
EQUITIES_CALCULATE_FEES = "/api/equities/calculate-fees"  # GET ?symbol&quantity
EQUITIES_LIMIT_FEES = "/api/equities/limit-order-fees"  # GET ?price&unit
EQUITIES_PLACE_TRADE = "/api/equities/place-trade"
EQUITIES_PENDING = "/api/equities/pending-orders"
EQUITIES_OPEN = "/api/equities/open-orders"
EQUITIES_EXECUTED = "/api/equities/executed-orders"
EQUITIES_HISTORY = "/api/equities/trade-history"

DEFAULT_MARKET = "NGX"

# Order enums from web client (module exporting buy/sell + order types)
TRADE_BUY = 0
TRADE_SELL = 1
ORDER_MARKET = 49
ORDER_LIMIT = 50
TIF_DAY = 0

INTEGRATION_BLOCKERS = [
    "No public API docs; endpoints observed from an authorized Wealth Hub session.",
    "API responses are AES-GCM encrypted client-side; connector decrypts with the web app key.",
    "Access tokens expire in ~5 minutes; connector refreshes via POST /api/auth/refresh {token}.",
    "Equity funding uses a VNUBAN from /api/equities/fund/bank-details; accounts without a "
    "brokerage wallet return VNUBAN retrieval failed.",
    "Stock trading needs COSEC / brokerage wallet setup (cosecStatus); empty portfolios are valid.",
]
