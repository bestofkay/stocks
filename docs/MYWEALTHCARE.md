# MyWealthCare connectors (PAC Securities)

**Status:** `pacsecurities` is **operational** (live-verified 2026-11-23).

MyWealthCare hosts multi-tenant Next.js portals (`{tenant}.portal.prod.mywealthcare.io`)
with NextAuth credential login and a batched tRPC API under `/api/trpc/*`.

| Provider id | Portal | Tenant cookie |
|-------------|--------|---------------|
| `pacsecurities` | https://pac-sec.portal.prod.mywealthcare.io | `mw-tenant-id=pac-sec` |

## Design

- `app/connectors/mywealthcare/` — shared base (`base.py`), path constants (`api_paths.py`), parsers (`parser.py`).
  Not a connector itself (no `connector.py`), so discovery skips it.
- `app/connectors/pacsecurities/connector.py` — thin subclass (origin, tenant, domains).
- Cookie session stored encrypted as `options_patch["api_session"]["cookies"]`.

## Auth

1. `GET /api/portal/tenant-host` (sets tenant context; cookie `mw-tenant-id` also required)
2. `GET /api/auth/csrf` → `csrfToken`
3. `POST /api/auth/callback/credentials` (form: username, password, optional twoFactorToken)
4. `GET /api/auth/session` → `user.clientId`, `clientCode`, `valuationCurrency`

## Pages → capabilities

| Capability | tRPC / source |
|------------|---------------|
| Accounts | `invest.getAccountsForClient` |
| Holdings | `reports.getClientValuationStatementReport` → `investmentAccounts[].positions` |
| Cash | Account `cashBalance` / valuation `totalCashBalance` |
| Transactions | `invest.listAccountCashTransactions` |
| Markets | `position.getMarketList` |
| Instruments | `position.listEquityByMarketCode` (input = market code string, e.g. `"NGX"`) |
| Orders | `order.validateOrder` then `order.addOrder` (+ `idempotencyId`) |
| Deposits | Account `virtualAccountNo` / `virtualAccountBankName` when present; else manual-funding fallback |

### Equity order body (MARKET)

Omit `limitPrice` / `stopPrice` for market orders (portal helper only attaches them for LIMIT/STOP).

`side` BUY/SELL · `orderType` MARKET/LIMIT · `tif` DAY · `secId` · `marketCode` · `requestedQty` ·
`assetType` EQUITY · `accountId` · `tradingAccountNo` · `currency` · `expires` · `autoApprove` false.

## Promote / live check

```powershell
$env:PAC_USER='testuser'; $env:PAC_PASS='...'
python scripts\record_pac_flow.py
# optional live 1-share GTCO market buy:
$env:RECORD_LIVE_ORDER='1'; python scripts\record_pac_flow.py
```

## Adding another MyWealthCare tenant

Copy `pacsecurities/connector.py`, set `origin`, `tenant_id`, `approved_domains`, and register a new `provider_id`.
