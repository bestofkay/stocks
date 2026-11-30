"""Capex parser unit tests (no live credentials)."""

from __future__ import annotations

from decimal import Decimal

from app.connectors.capex import parser
from app.connectors.capex.connector import CapexConnector
from app.connectors.models import ImplementationStatus


def test_capex_metadata_is_scaffolded():
    meta = CapexConnector.metadata()
    assert meta.provider_id == "capex"
    assert meta.implementation_status == ImplementationStatus.SCAFFOLDED
    assert meta.operational is False
    assert "app.capexng.com" in meta.approved_domains


def test_account_from_profile_and_cscs():
    account = parser.account_from_profile(
        {"first_name": "James", "last_name": "Doe", "email": "user@example.com", "uid": "u-1", "account_type": "individual"},
        cash=Decimal("1500"),
        cscs_number="12345678",
    )
    assert account.external_account_id == "u-1"
    assert account.account_name.startswith("James Doe")
    assert "12345678" in account.account_name
    assert account.cash_balance == Decimal("1500")
    assert account.currency == "NGN"


def test_cscs_number_uses_spa_field():
    assert parser.cscs_number({"status": "success", "cscs_number": "998877", "chn": "CHN1"}) == "998877"


def test_holdings_from_subscription_aliases():
    rows = [
        {
            "fund_name": "Capex Money Market",
            "fund_code": "CMM",
            "units": "10.5",
            "nav": "1.25",
            "current_value": "13.13",
        }
    ]
    holdings = parser.holdings_from_rows(rows, asset_type="mutual_fund")
    assert len(holdings) == 1
    assert holdings[0].symbol == "CMM"
    assert holdings[0].security_name == "Capex Money Market"
    assert holdings[0].quantity == Decimal("10.5")
    assert holdings[0].market_value == Decimal("13.13")
    assert holdings[0].asset_type == "mutual_fund"


def test_as_rows_unwraps_subscriptions():
    payload = {"subscriptions": [{"name": "Growth Fund", "units": 2}]}
    assert parser.as_rows(payload)[0]["name"] == "Growth Fund"


def test_summary_from_dashboard():
    summary = parser.summary_from_dashboard(
        {"total_value": {"amount": 5000}, "cash_balance": 200, "invested_amount": 4800}
    )
    assert summary is not None
    assert summary.total_market_value == Decimal("5000")
    assert summary.cash_value == Decimal("200")
    assert summary.total_cost_basis == Decimal("4800")


def test_instruments_search():
    rows = [
        {"name": "Capex Equity Fund", "fund_code": "CEF", "nav": 4.2},
        {"symbol": "GTCO", "name": "GTCO", "offer_price": 90},
    ]
    found = parser.instruments_from_rows(rows, market_id="FUNDS", asset_type="mutual_fund", search="equity")
    assert len(found) == 1
    assert found[0].symbol == "CEF"
    assert found[0].last_price == Decimal("4.2")
