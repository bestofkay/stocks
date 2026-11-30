# Capital Express (Capex) Connector Status

**Implementation status: `scaffolded`** (routes observed 2026-11-23; live login blocked by upstream 502)

## Platform

- Portal: `https://app.capexng.com/` (Capital Express Securities — Next.js on Vercel)
- API: same-origin BFF under `https://app.capexng.com/api`
- Auth: `POST /api/auth/login` `{email, password}`
- The SPA then calls Auth.js `signIn("credentials")` with `access`, `refresh`, `uid`, `email`, `first_name`, `last_name`, `is_email_verified`, `account_type`, `kyc_status`, `avatar_url`
- Later reads send the session cookie. The connector also sends `Authorization: Bearer <access>`
- Connector type: `authenticated_http`

## Observed routes

Confirmed by an exact `x-matched-path` (not a dynamic catch-all):

| Method | Path | BFF error while upstream was down |
|--------|------|-------------------------------------|
| POST | `/api/auth/login` | Login failed |
| GET | `/api/accounts/profile/me` | Failed to fetch profile |
| GET | `/api/accounts/dashboard` | Failed to fetch dashboard data |
| GET | `/api/cscs/account` | Failed to fetch CSCS account |
| GET | `/api/mutual-funds/funds` | An error occurred |
| GET | `/api/mutual-funds/subscriptions` | Failed to fetch subscriptions |
| GET | `/api/mutual-funds/orders` | Failed to fetch purchase orders |
| GET | `/api/mutual-funds/redemptions` | Failed to fetch redemption requests |
| GET | `/api/ipos` | Failed to fetch IPO listings |
| GET | `/api/ipos/subscriptions` | Failed to fetch IPO subscriptions |
| GET | `/api/wallet/banks` | Failed to fetch banks |
| GET | `/api/wallet/bank-accounts` | Failed to fetch bank accounts |

SPA-confirmed response fields:

- Profile: `first_name`, `last_name`, `email`, `phone_number`
- CSCS account: `status`, `cscs_number`, `chn`, `ref_no`, `member_code`, `account_type`, `submitted_at`, `completed_at`, `comment`
- Payout bank (not broker funding): `uid`, `bank_name`, `bank_code`, `account_number`, `account_name`, `is_primary`

No equity order route matched the names suggested by the `/securities/stocks` screens. Stock positions are parsed only when the dashboard payload includes them.

## Why it is not operational

On 2026-11-23 `POST /api/auth/login` returned HTTP 502 `{"success":false,"message":"Login failed"}` for the supplied account and for an obviously wrong password. The same 502 hit every portfolio route above. That is the Next.js proxy failing to reach its upstream, so a live portfolio sync could not be recorded.

Promote to `operational` after `scripts/record_capex_flow.py` authenticates and returns accounts.

## Manual re-test

```powershell
$env:CAPEX_USER='your-email'
$env:CAPEX_PASS='your-password'
python scripts\record_capex_flow.py
```
