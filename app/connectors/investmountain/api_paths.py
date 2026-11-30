"""InvestMountain (Tradebook / ASP.NET Boilerplate) observed API surface.

SPA: https://investmountain.com  (React Tradebook)
API: https://investmountain.com:21021  (from GET /Home/Configuration → remoteServiceBaseUrl)

Auth: POST /api/TokenAuth/Authenticate → Bearer accessToken (Abp.AuthToken).
"""

from __future__ import annotations

APP_ORIGIN = "https://investmountain.com"
API_BASE = "https://investmountain.com:21021"

APPROVED_DOMAINS: frozenset[str] = frozenset(
    {
        "investmountain.com",
    }
)

CONFIGURATION = f"{APP_ORIGIN}/Home/Configuration"
# API host also serves Configuration; SPA reads remoteServiceBaseUrl from either.
API_CONFIGURATION = f"{API_BASE}/Home/Configuration"

AUTHENTICATE = f"{API_BASE}/api/TokenAuth/Authenticate"
SESSION = f"{API_BASE}/api/services/app/Session/GetCurrentLoginInformations"
USER_CONFIG = f"{API_BASE}/AbpUserConfiguration/GetAll"

BALANCE = f"{API_BASE}/api/services/app/Order/GetDashAccountBalance"
HOLDINGS = f"{API_BASE}/api/services/app/BackOffice/GetDashAccountPortfolioHolding"
VALUATION = f"{API_BASE}/api/services/app/BackOffice/GetDashAccountPortfolioValuation"
STOCK_ORDERS = f"{API_BASE}/api/services/app/Order/GetStockOrders"
ORDER_SUMMARY = f"{API_BASE}/api/services/app/Order/GetOrderTransactionSummary"
SEND_ORDER = f"{API_BASE}/api/services/app/Order/SendNewOrder"
CANCEL_ORDER = f"{API_BASE}/api/services/app/Order/SendCancelOrderRequest"

SECURITY_LISTS = f"{API_BASE}/api/services/app/MarketData/GetSecurityLists"
MARKET_STATS = f"{API_BASE}/api/services/app/MarketData/GetMarketStats"
PRICE_LIMIT = f"{API_BASE}/api/services/app/MarketData/GetPriceLimitRange"

DEFAULT_MARKET = "NGX"
DEFAULT_TENANT_ID = "1"

# FIX-style codes observed working against GetOrderTransactionSummary (2026-11-23).
SIDE_BUY = "1"
SIDE_SELL = "2"
ORDER_TYPE_MARKET = "1"
ORDER_TYPE_LIMIT = "2"
TIF_DAY = "0"

INTEGRATION_BLOCKERS = [
    "No public investor API docs; surface taken from Tradebook SPA + swagger on :21021.",
    "API host is investmountain.com:21021 (not the SPA :443 origin).",
    "No virtual-account / VNUBAN endpoint in swagger — funding is manual via the desk; "
    "connector returns CSCS account as transfer reference.",
    "Order side/type use FIX numeric codes (1=Buy/Market, 2=Sell/Limit).",
]
