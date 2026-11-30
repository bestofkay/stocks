# Coronation Wealth Connector Status

**Implementation status: `operational`** (verified with authorized live login, 2026-11-16)

## Platform

- Portal: `https://wealth.coronation.ng/` (Coronation AIP / Wealth Hub — Next.js)
- Auth: `POST /api/auth/sign-in` `{email, password}` → `{success, data:{token, refresh_token, expires_in (~300s), …}}`
- Session cookie: `access_token=<JWT>` (Bearer is **not** accepted; “Token not provided”)
- Refresh: `POST /api/auth/refresh` `{token: <refresh_token>}` → new access token
- Most `/api/*` JSON envelopes encrypt `data` / `error` as `{encrypted:true, payload:<b64>}` — AES-GCM with the web client key; connector decrypts the same way
- Connector type: `authenticated_http`; tokens stored encrypted as `options_patch["api_session"]`

## Verified flow

1. Login → profile (`/api/user/profile`)
2. `/api/portfolio/full` — equities (`userStocks`) + funds (`userFunds`) + balance summary
3. `/api/equities/balance` — brokerage wallet cash (may report “Wallet not set up”)
4. `/api/equities/explore` — NGX stock list; `/api/equities/stock-details` POST `{symbol}`
5. Fee preview: `/api/equities/calculate-fees`, `/api/equities/limit-order-fees`
6. Orders: `POST /api/equities/place-trade` with SymPlus-style fields (`stockCode`, `sTradeAction` 0/1, `sOrderType` 49/50, …)
7. Deposits: `GET /api/equities/fund/bank-details` → `investment_account.{BankName,AccountNumber}` (VNUBAN). Fails until brokerage wallet/VA is issued.

## Caveats

- Access tokens expire in ~5 minutes; always refresh.
- Empty stock/fund portfolios are valid when COSEC/CAM products are not funded yet.
- VNUBAN funding endpoint can 400/500 when the wallet is unset — connector surfaces a clear 422.
- Live order acceptance depends on wallet balance / COSEC status.

## Manual re-test

```powershell
$env:COR_USER='you@email.com'
$env:COR_PASS='your-password'
python scripts\record_coronation_flow.py
$env:RECORD_LIVE_ORDER='1'
python scripts\record_coronation_api_flow.py
```
