# Capital Bancorp (TradePal) Connector Status

**Implementation status: `operational`** (verified with authorized live login, 2026-11-23)

## Platform

- Portal: `https://www.capitalbancorpngonline.com/Bancorp_TradePal/` (InfoWARE Blazor TradePal)
- Login URL: `/Bancorp_TradePal/login`
- Auth: HTML form POST after Blazor hydration
  - `m_eBiz_Auth.CustAID` (**TradePal UserID**, numeric — not email)
  - `m_eBiz_Auth.CurrentPWD` (Password)
  - `__RequestVerificationToken`
- Post-login: `/Bancorp_TradePal/dashboard`
- Connector type: `browser_automation` (Playwright)

## Verified flow

1. Login with UserID `100000001` → dashboard for **DOE, JOHN**
2. Dashboard scrape:
   - Balance Available for Purchases / Your Balance Details
   - Portfolio Holding table (0 stocks on discovery account — valid empty)
   - Portfolio Holding Summary totals
3. Trade Status page observed at `/tradestatus` (0 open orders)

## Caveats

- Email login fails; use the numeric TradePal UserID.
- Orders (Trade Pro / Trade Wizard) and Deposit Funds are in the sidebar but not automated yet.
- Sync depends on Playwright rendering the Blazor dashboard.

## Manual re-test

```powershell
$env:CB_USER='100000001'
$env:CB_PASS='your-password'
python scripts\record_capitalbancorp_flow.py
```
