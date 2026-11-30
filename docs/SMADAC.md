# SMADAC Securities Limited (SMATrade) Connector Status

**Implementation status: `operational`** (verified with authorized live login, 2026-11-23)

## Platform

- Portal: `https://online.smadacsecuritiesltd.com/customers/` (SMATrade — Caladata Folio / CitiTrader)
- Same stack as Atlass Portfolios. Shared implementation: `app/connectors/caladata_folio`
- Auth: `POST /folio/authCustomer?a=v` then `POST /folio/authCustomer` with `un` + double-SHA-512 hex password (`hex_hlp85` in `folio-web-min008.js`)
- Session cookies: `JSESSIONID`, `U_ID`
- Data plane: WebSocket `wss://online.smadacsecuritiesltd.com/cftrader?id={userId}`
- Logout (required): `GET /customers/logoutUser?e=ft` — portal enforces **single concurrent login**
- Connector type: `authenticated_http` (+ WebSocket); cookies/settings stored encrypted as `options_patch["api_session"]`

## Verified flow

1. Form login → session cookies + WA settings bootstrap (`tradeAccounts`, `id`)
2. `ftwsdshbrds` / `all` — cash (`avail_bal`), portfolio valuation summary
3. `ftwsexchs` / `slct` — NGX and NASD
4. `ftwsmds` / `mde` — securities snapshot (empty in the 2026-11-23 session)
5. `ftwspfs` / `lst` — per-symbol portfolio grid. The portal query includes the open session plus `mktSeg: "-"` (all segments). Without that filter the grid is empty and the connector falls back to the dashboard asset-class row.
6. Deposit instructions — trading-account reference. `canPayOnline=false` on this portal
7. Open FIX session observed: `ftwsfes` / `snlst` with `on:true` (`SMADAC - NGX`, session `1`)

Live portfolio read: one brokerage account, cash NGN 132.96, equity summary quantity 20 / market value NGN 1,836.00 (dashboard stamp Fri 20 Nov 2026).

## Caveats

- Provider allows only one active login; always call logout / `disconnect()` to release the lock.
- When the per-symbol grid is empty, holdings are the dashboard asset class (for example one `Equity` row), not individual tickers. A live read on 2026-11-23 with `mktSeg: "-"` returned 20 FIDSON.
- Online card funding is off; fund via SMADAC using the trading account reference.
- Equity orders use the shared Folio path (`ftwsoms` for traders, `ftwsmndts` for customers) and need an open FIX session. The record script does not submit an order unless `RECORD_LIVE_ORDER=1`.

## Manual re-test

```powershell
$env:SMADAC_USER='your-login-id'
$env:SMADAC_PASS='your-password'
python scripts\record_smadac_flow.py
```
