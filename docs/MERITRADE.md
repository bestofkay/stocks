# Meritrade Connector Status

**Implementation status: `operational`** (verified with authorized live login, 2026-11-23)

## Platform

- Portal: `https://app.meritrade.com/` (Meristem Meritrade — Vite/React SPA)
- API: `https://api.meritrade.com/api/v1`
- Auth: `POST /login` `{email, password}` → `{status, data:{token, refresh_token, expires_in (~3600), user…}}`
  (`email` accepts username or email)
- Session: `Authorization: Bearer <token>` + `channel: web` + fixed SPA `X-Registration-Key`
- Connector type: `authenticated_http`; tokens stored encrypted as `options_patch["api_session"]`

## Verified flow

1. Login → profile (`GET /user/profile`)
2. `GET /user/portfolio` — investment accounts (portfolio_id, CSCS/CHN, valuation)
3. `GET /user/portfolio/holdings/{portfolio_id}` — equity positions
4. `GET /user/balance/{portfolio_id}` — available cash
5. `GET /user/wallet/account/{portfolio_id}` — Paystack-Titan VNUBAN funding details
6. `GET /securities` — NGX instrument list
7. Orders: `GET /user/trade/order/terms` → `POST /user/trade/order/validate` → `POST /user/trade/order/submit`
   (body uses `cash_account_id` = portfolio_id, plus `security`, `order_type` BUY/SELL, `price_type`, `quantity`, `limit_price`, `order_term`)

## Caveats

- SPA refresh route `POST /auth/refresh-token` returned 404 during discovery; connector re-logins with password when the access token expires (~1h).
- Empty holdings are valid for new/unfunded portfolios.
- Live order acceptance depends on cash balance / market hours / optional trading PIN.

## Manual re-test

```powershell
$env:MERIT_USER='your-username'
$env:MERIT_PASS='your-password'
python scripts\record_meritrade_flow.py
$env:RECORD_LIVE_ORDER='1'
python scripts\record_meritrade_flow.py
```
