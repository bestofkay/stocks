"""InvestMountain parser + connector tests — no network."""

from __future__ import annotations

import json
from decimal import Decimal

import httpx
import pytest

from app.connectors.investmountain import parser
from app.connectors.investmountain.connector import InvestMountainConnector
from app.connectors.models import OrderRequest, OrderSide, OrderType
from app.core.errors import AppError


SESSION = {
    "result": {
        "user": {
            "name": "JOHN JAMES",
            "surname": "DOE",
            "userName": "JOHN",
            "emailAddress": "user@example.com",
            "userTradingAccounts": [{"cscsAccount": "138059407"}],
            "id": 10208,
        },
        "tenant": {"tenancyName": "Default", "name": "Default", "id": 1},
    },
    "success": True,
}

BALANCE = {
    "result": {
        "balance": 1950.0,
        "pendingBalance": 0.0,
        "backOfficeBalance": 1950.0,
        "sufficient": False,
        "totalAmount": 0.0,
    },
    "success": True,
}

VALUATION = {
    "result": [
        {
            "security": "GTCO",
            "totalHolding": 10,
            "actualAvgCost": 100.0,
            "totalCost": 1000.0,
            "currentPrice": 111.1,
            "totalPortfolioValue": 1111.0,
            "profitLoss": 111.0,
        }
    ],
    "success": True,
}

SECURITIES = {
    "result": {
        "items": [
            {
                "securityID": "GTCO",
                "securitySubType": "EQTY",
                "securityDesc": "GUARANTY TRUST HOLDING COMPANY PLC",
                "securityIDSource": "99",
                "securityType": "CS",
                "symbol": "GUARANTY TRUST HOLDING COMPANY PLC",
                "tradingReferencePrice": 114.0,
                "id": 218,
            },
            {
                "securityID": "ABB2026S0",
                "securitySubType": "DEBT",
                "securityDesc": "15.50% ACS JUL 2026",
                "securityIDSource": "99",
                "id": 1,
            },
        ]
    },
    "success": True,
}

STATS = {
    "result": {
        "items": [
            {
                "securityID": "GTCO",
                "lastTradedPrice": 111.1,
                "securitySubType": "EQTY",
            }
        ]
    },
    "success": True,
}


def test_parser_session_accounts_holdings_instruments_deposit():
    cscs = parser.cscs_accounts_from_session(SESSION)
    assert cscs == ["138059407"]
    name = parser.user_display_name(SESSION)
    assert name and "JOHN" in name
    accts = parser.accounts_from_trading(cscs, balances={"138059407": Decimal("1950")}, display_name=name)
    assert accts[0].external_account_id == "138059407"
    assert accts[0].cash_balance == Decimal("1950")
    assert parser.cash_from_balance(BALANCE) == Decimal("1950")
    holdings = parser.holdings_from_valuation(VALUATION["result"])
    assert holdings[0].symbol == "GTCO" and holdings[0].quantity == Decimal("10")
    summary = parser.summary_from_valuation(VALUATION["result"], cash=Decimal("1950"))
    assert summary is not None
    assert summary.total_market_value == Decimal("1111.0")
    inst = parser.instruments_from_securities(
        SECURITIES["result"]["items"],
        stats_by_id={"GTCO": STATS["result"]["items"][0]},
        search="GT",
        page=1,
        per_page=10,
    )
    assert [i.symbol for i in inst.instruments] == ["GTCO"]
    assert inst.instruments[0].last_price == Decimal("111.1")
    dep = parser.deposit_fallback(
        provider_name="InvestMountain",
        cscs_account="138059407",
        account_name=name,
    )
    assert dep.provider_reference == "138059407"
    assert dep.account_number is None


def test_order_result_parser():
    payload = {
        "result": {
            "order": {"orderID": "OID-1", "clOrdID": "CL-1", "orderStatus": "New", "cumQty": 0},
            "message": "Accepted",
        },
        "success": True,
    }
    result = parser.order_result_from_response(payload, side=OrderSide.BUY, symbol="GTCO")
    assert result.external_order_id == "OID-1"
    assert result.symbol == "GTCO"
    assert result.message == "Accepted"


class FakeImApi:
    def __init__(self) -> None:
        self.posts: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/api/TokenAuth/Authenticate"):
            body = json.loads(request.content.decode())
            if body.get("userNameOrEmailAddress") == "testuser" and body.get("password") == "pw":
                return httpx.Response(
                    200,
                    json={
                        "result": {
                            "accessToken": "tok-1",
                            "expireInSeconds": 86400,
                            "userId": 10208,
                        },
                        "success": True,
                    },
                )
            return httpx.Response(
                200,
                json={"result": None, "success": False, "error": {"message": "bad creds"}},
            )
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return httpx.Response(401, json={"success": False, "error": {"message": "unauthorized"}})
        if path.endswith("/Session/GetCurrentLoginInformations"):
            return httpx.Response(200, json=SESSION)
        if path.endswith("/Order/GetDashAccountBalance"):
            return httpx.Response(200, json=BALANCE)
        if path.endswith("/BackOffice/GetDashAccountPortfolioValuation"):
            return httpx.Response(200, json=VALUATION)
        if path.endswith("/BackOffice/GetDashAccountPortfolioHolding"):
            return httpx.Response(200, json={"result": [], "success": True})
        if path.endswith("/MarketData/GetSecurityLists"):
            return httpx.Response(200, json=SECURITIES)
        if path.endswith("/MarketData/GetMarketStats"):
            return httpx.Response(200, json=STATS)
        if path.endswith("/Order/GetOrderTransactionSummary"):
            return httpx.Response(
                200,
                json={
                    "result": {"sufficient": True, "totalAmount": 139.25, "balance": 1810.75},
                    "success": True,
                },
            )
        if path.endswith("/Order/SendNewOrder"):
            self.posts.append(json.loads(request.content.decode()))
            return httpx.Response(
                200,
                json={
                    "result": {
                        "order": {"orderID": "OID-99", "orderStatus": "New", "cumQty": 0},
                        "message": "Order accepted",
                    },
                    "success": True,
                },
            )
        if path.endswith("/Home/Configuration"):
            return httpx.Response(
                200,
                json={"remoteServiceBaseUrl": "https://investmountain.com:21021/", "appBaseUrl": "https://investmountain.com/"},
            )
        return httpx.Response(404, json={"success": False, "error": {"message": f"missing {path}"}})


@pytest.mark.asyncio
async def test_connector_auth_sync_order():
    fake = FakeImApi()
    transport = httpx.MockTransport(fake)
    conn = InvestMountainConnector()
    conn.transport = transport
    try:
        auth = await conn.authenticate({"username": "testuser", "password": "pw"})
        assert auth.success
        assert auth.session_metadata["cscs_accounts"] == ["138059407"]

        accounts = await conn.get_accounts()
        assert len(accounts) == 1
        assert accounts[0].cash_balance == Decimal("1950")

        holdings = await conn.get_holdings(accounts[0])
        assert holdings[0].symbol == "GTCO"

        cash = await conn.get_cash_balance(accounts[0])
        assert cash == Decimal("1950")

        summary = await conn.get_portfolio_summary(accounts[0])
        assert summary is not None
        assert summary.cash_value == Decimal("1950")

        dep = await conn.get_deposit_instructions()
        assert dep.provider_reference == "138059407"

        markets = await conn.list_markets()
        assert markets[0].market_id == "NGX"

        instruments = await conn.list_instruments(search="GTCO", page=1, per_page=5)
        assert instruments.total == 1

        result = await conn.place_order(
            OrderRequest(
                side=OrderSide.BUY,
                symbol="GTCO",
                quantity=Decimal("1"),
                order_type=OrderType.MARKET,
                account_external_id="138059407",
            )
        )
        assert result.external_order_id == "OID-99"
        assert fake.posts[0]["side"] == "1"
        assert fake.posts[0]["orderType"] == "1"
        assert fake.posts[0]["security"] == "GTCO"
        assert fake.posts[0]["account"] == "0138059407"  # zero-padded CSCS
        assert fake.posts[0]["securitySubType"] == "EQTY"
    finally:
        await conn.disconnect()


@pytest.mark.asyncio
async def test_connector_bad_login():
    transport = httpx.MockTransport(FakeImApi())
    conn = InvestMountainConnector()
    conn.transport = transport
    try:
        auth = await conn.authenticate({"username": "x", "password": "y"})
        assert not auth.success
    finally:
        await conn.disconnect()


@pytest.mark.asyncio
async def test_connector_unknown_symbol():
    transport = httpx.MockTransport(FakeImApi())
    conn = InvestMountainConnector()
    conn.transport = transport
    try:
        auth = await conn.authenticate({"username": "testuser", "password": "pw"})
        assert auth.success
        with pytest.raises(AppError) as exc:
            await conn.place_order(
                OrderRequest(
                    side=OrderSide.BUY,
                    symbol="NOSUCH",
                    quantity=Decimal("1"),
                    order_type=OrderType.MARKET,
                )
            )
        assert exc.value.status_code == 422
    finally:
        await conn.disconnect()
