"""Meritrade parser unit tests (no live credentials)."""

from __future__ import annotations

from decimal import Decimal

from app.connectors.meritrade import parser


def test_accounts_from_portfolio():
    rows = [
        {
            "portfolio_id": 57003077,
            "customer_name": "FALUYI KAYODE/131411968",
            "portfolio_type": "DIRECT CASH STLMT",
            "available_cash": {"currency": "NGN", "amount": 0},
        }
    ]
    accts = parser.accounts_from_portfolio(rows, balances={"57003077": Decimal("990")})
    assert len(accts) == 1
    assert accts[0].external_account_id == "57003077"
    assert accts[0].cash_balance == Decimal("990")
    assert "DIRECT CASH STLMT" in (accts[0].account_name or "")


def test_holdings_from_rows():
    rows = [
        {
            "security_name": "GTCO",
            "company_name": "Guaranty Trust Holding",
            "quantity_held": 10,
            "cost_basis": 50,
            "market_price": 118.7,
            "valuation": 1187,
            "gain": 68.7,
        }
    ]
    holdings = parser.holdings_from_rows(rows)
    assert len(holdings) == 1
    assert holdings[0].symbol == "GTCO"
    assert holdings[0].quantity == Decimal("10")
    assert holdings[0].market_value == Decimal("1187")


def test_deposit_from_wallet():
    dep = parser.deposit_from_wallet(
        {
            "data": {
                "bank_name": "Paystack-Titan",
                "account_number": "9633551874",
                "account_name": "MERISTEMSTOCK/FALUYI KAYODE",
            }
        }
    )
    assert dep.account_number == "9633551874"
    assert dep.bank_name == "Paystack-Titan"


def test_instruments_from_securities():
    rows = [
        {"symbol": "GTCO", "companyName": "GTCO PLC", "currentValue": 118.7, "currency": "NGN", "id": 1},
        {"symbol": "ZENITHBANK", "companyName": "Zenith", "currentValue": 50, "id": 2},
    ]
    result = parser.instruments_from_securities(rows, search="GT", page=1, per_page=10)
    assert result.total == 1
    assert result.instruments[0].symbol == "GTCO"


def test_summary_from_portfolio_row():
    row = {
        "current_valuation": {"currency": "NGN", "amount": 1000},
        "cost_basis": {"currency": "NGN", "amount": 800},
        "available_cash": {"currency": "NGN", "amount": 100},
    }
    summary = parser.summary_from_portfolio_row(row, cash=Decimal("990"))
    assert summary is not None
    assert summary.total_market_value == Decimal("1000")
    assert summary.cash_value == Decimal("990")
