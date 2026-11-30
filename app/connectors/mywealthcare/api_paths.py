"""Shared MyWealthCare HTTP paths and caveats."""

from __future__ import annotations

CSRF = "/api/auth/csrf"
CREDENTIALS = "/api/auth/callback/credentials"
SESSION = "/api/auth/session"
TENANT_HOST = "/api/portal/tenant-host"
TRPC = "/api/trpc"

# Queries
INVEST_ACCOUNTS = "invest.getAccountsForClient"
INVEST_ACCOUNTS_FULL = "invest.getInvestmentAccounts"
VALUATION = "reports.getClientValuationStatementReport"
MARKET_LIST = "position.getMarketList"
LIST_EQUITY = "position.listEquityByMarketCode"
CASH_TXNS = "invest.listAccountCashTransactions"
EQUITY_ORDERS = "order.listAccountEquityOrders"
OPEN_EXCHANGE_ORDERS = "invest.listOpenExchangeOrders"
SETTLEMENT_BANKS = "crm.listApprovedSettlementBanks"

# Mutations
VALIDATE_ORDER = "order.validateOrder"
ADD_ORDER = "order.addOrder"

COMMON_BLOCKERS = [
    "No public API docs; paths observed from authorized MyWealthCare portal sessions.",
    "Auth is NextAuth credentials + cookie session; mw-tenant-id must match the tenant.",
    "Dedicated virtual-account funding is returned when the account has virtualAccountNo; "
    "otherwise deposit instructions fall back to trading-account reference guidance.",
]
