# AVA Securities Limited Connector Status

**Implementation status: `operational`** (verified with authorized live login, 2026-11-23)

## Platform

- Portal: `https://invest.avacapitalplcgroup.com` (Oracle APEX 24.2 / ORDS, app `1300`, alias `portal13001155`)
- Auth: `GET /ords/f?p=1300:LOGIN_DESKTOP`, then `POST /ords/wwv_flow.accept` with `p_request=LOGIN` and `p_json` (page items, protected checksum, salt). A success body is `{"redirectURL": ".../dashboard?session=..."}`.
- Session: ORDS cookie plus the `session` query value. Logout is `GET /ords/r/avaweb/portal13001155/199?session={id}`.
- Connector type: `authenticated_http`

## Verified flow

1. Login → dashboard. The header label is the client code and name. Content rows list cash accounts and an Equities total.
2. `cash-accounts?clear=2000000` — available cash in `P2000000_AVL_VAL` (NGN 202.32 on the 2026-11-23 read). This page does not need a checksum.
3. `market-accounts` (checksum from the dashboard) — interactive report via `POST /ords/wwv_flow.ajax?p_context=...` with `p_widget_name=worksheet` and `p_widget_mod=PULL`. One NGX account, `0138060168` / `NSE1`.
4. That row links to a valuation PDF (`display_blob_file_usr`). The PDF is the previous business day and is where symbol, quantity, and average cost come from.
5. Dashboard chart ajax returns the live slice (Cash and each symbol's market value). The connector replaces the PDF market value with that live figure and sets price to live value / quantity.

Live read on 2026-11-23: client `001234`, cash NGN 202.32, FCMB quantity 70, average cost 11.40, cost 797.68, live market value NGN 805.00 (chart price 11.50). An earlier call the same afternoon showed the chart and the market-accounts grid at NGN 819.00.

## Caveats

- Quantity and average cost are from the valuation PDF, which is stamped as of the previous business day. A trade placed today is not in that PDF until the next valuation. The market value is the live chart figure when the symbol matches.
- The market-accounts gain/loss column is not the same as market value minus WAC, so holdings use market value minus cost basis.
- The cash deposit page is a form. No dedicated bank virtual account was shown, so deposit instructions are not advertised.
- Live trading is a separate modal. Order placement is not implemented.
- Pages other than cash accounts need the checksum from the logged-in dashboard. A URL without it returns a session-protection error.

## Manual re-test

```powershell
$env:AVA_USER='your-user-id'
$env:AVA_PASS='your-password'
python scripts\record_ava_flow.py
```
