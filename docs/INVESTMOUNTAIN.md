# InvestMountain (Tradebook)

**Status:** `investmountain` is **operational** (live-verified 2026-11-23).

SPA: https://investmountain.com (ASP.NET Boilerplate React “Tradebook”)  
API: https://investmountain.com:21021 (`remoteServiceBaseUrl` from `GET /Home/Configuration`)

## Design

- `app/connectors/investmountain/` — `api_paths.py`, `parser.py`, `connector.py`
- Bearer `accessToken` from `POST /api/TokenAuth/Authenticate`
- Session blob stored encrypted as `options_patch["api_session"]["token"]`
- CSCS trading account(s) from `Session/GetCurrentLoginInformations` → `user.userTradingAccounts[].cscsAccount`

## Auth

1. `POST https://investmountain.com:21021/api/TokenAuth/Authenticate`  
   body: `{ userNameOrEmailAddress, password, rememberClient }`
2. `Authorization: Bearer <accessToken>` (+ `Abp.TenantId: 1`)
3. `GET /api/services/app/Session/GetCurrentLoginInformations`

Do **not** call TokenAuth on the SPA `:443` host — it returns HTML/500.

## Pages → capabilities

| Capability | Endpoint |
|------------|----------|
| Accounts | Session `userTradingAccounts` + `Order/GetDashAccountBalance?cscsAccount=` |
| Holdings | `BackOffice/GetDashAccountPortfolioValuation?cscsAcct=` (fallback: `…PortfolioHolding`) |
| Cash | `Order/GetDashAccountBalance` → `balance` / `backOfficeBalance` |
| Markets | Static NGX |
| Instruments | `MarketData/GetSecurityLists` (+ optional `GetMarketStats` for last price) |
| Orders | `Order/GetOrderTransactionSummary` then `Order/SendNewOrder` |
| Deposits | Manual desk funding (no VNUBAN in swagger) — CSCS as `provider_reference` |

### Equity order body (FIX codes)

| Field | Value |
|-------|--------|
| `side` | `1` Buy / `2` Sell |
| `orderType` | `1` Market / `2` Limit |
| `security` | `securityID` (e.g. `GTCO`) |
| `securityIDSource` / `securitySubType` | From security list (`99` / `EQTY`) |
| `account` | CSCS number |
| `volume` | shares |
| `price` | limit price, or `0` for market |
| `timeInForce` | `0` (Day) |

## Promote / live check

```powershell
$env:IM_USER='user@example.com'; $env:IM_PASS='...'
python scripts\record_investmountain_flow.py
# optional live 1-share GTCO market buy:
$env:RECORD_LIVE_ORDER='1'; python scripts\record_investmountain_flow.py
```

## Caveats

- API is on port **21021**, not the public SPA origin.
- No virtual-account endpoint — confirm funding bank details with InvestMountain.
- CSCS is zero-padded to 10 digits on order submit (`138059407` → `0138059407`).
- Live market buy verified 2026-11-23: 1 GTCO filled @ 111.9 (orderStatus `2`).
- Back-office holdings/valuation can lag briefly after a fill.
