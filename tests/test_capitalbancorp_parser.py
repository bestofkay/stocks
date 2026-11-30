"""Capital Bancorp parser unit tests (no live credentials)."""

from __future__ import annotations

from decimal import Decimal

from app.connectors.capitalbancorp import parser

DASHBOARD = """
Bancorp Securities Limited
Welcome, DOE, JOHN !
Welcome DOE, JOHN !
Dashboard
My Dashboard
Your Balance Details
₦12.50
₦0.00
Balance Available for Purchases
₦12.50
Open Orders
Trade Pro
Trade Wizard
Portfolio Holding (Displaying 1 stocks)
Symbol	Quantity	Market Value	% Chg
GTCO	10	₦1187.00	1.2
Total Market Value	₦1187.00
Total Change (%)	1.20%
Analyze My Portfolio
Portfolio Holding Summary
Summary	Value
Total Cost	₦1000.00
Total Fees	₦0.00
Total Market Value	₦1187.00
Total Gain/Loss	₦187.00
Total Gain/Loss (%)	18.70%
"""


def test_login_error_from_text():
    text = "Login\nAuthentication Failed: Invalid User/Password Credentials\n"
    assert "Invalid User/Password" in (parser.login_error_from_text(text) or "")


def test_dashboard_accounts_cash_holdings_summary():
    accounts = parser.accounts_from_dashboard(DASHBOARD, user_id="100000001")
    assert accounts[0].external_account_id == "100000001"
    assert "DOE" in accounts[0].account_name
    assert accounts[0].cash_balance == Decimal("12.50")

    assert parser.cash_from_dashboard(DASHBOARD) == Decimal("12.50")

    holdings = parser.holdings_from_dashboard(DASHBOARD)
    assert len(holdings) == 1
    assert holdings[0].symbol == "GTCO"
    assert holdings[0].quantity == Decimal("10")
    assert holdings[0].market_value == Decimal("1187.00")

    summary = parser.summary_from_dashboard(DASHBOARD)
    assert summary.total_market_value == Decimal("1187.00")
    assert summary.total_cost_basis == Decimal("1000.00")
    assert summary.cash_value == Decimal("12.50")


def test_empty_holdings():
    text = "Portfolio Holding (Displaying 0 stocks)\nSymbol\tQuantity\tMarket Value\nTotal Market Value\t₦0.00\n"
    assert parser.holdings_from_dashboard(text) == []
