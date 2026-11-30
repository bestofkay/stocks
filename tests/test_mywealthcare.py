"""MyWealthCare / PAC Securities parser + connector tests — no network."""

from __future__ import annotations

import json
from decimal import Decimal
from urllib.parse import parse_qs

import httpx
import pytest

from app.connectors.models import OrderRequest, OrderSide, OrderType
from app.connectors.mywealthcare import parser
from app.connectors.pacsecurities.connector import PacSecuritiesConnector
from app.core.errors import AppError


ACCOUNT = {
    "id": "acct-1",
    "accountLabel": "Test / 123",
    "accountNo": "0001",
    "currency": "NGN",
    "cashBalance": 584.33,
    "tradingAccountNo": "0138060169",
    "virtualAccountNo": None,
    "virtualAccountBankName": None,
}

VALUATION = {
    "currency": "NGN",
    "currentAccountValue": 967.58,
    "totalCashBalance": 584.33,
    "totalPositionBalance": 967.58,
    "totalPositionCost": 415.662,
    "investmentAccounts": [
        {
            "accountId": "acct-1",
            "positions": [
                {
                    "marketId": "NGX",
                    "secId": "ACCESSCORP",
                    "secDesc": "ACCESS HOLDINGS PLC",
                    "instrumentType": "EQUITY",
                    "price": 25.55,
                    "quantity": 15,
                    "currency": "NGN",
                    "positionCost": 415.662,
                    "positionValue": 383.25,
                    "avgCost": 27.7108,
                    "gain": -32.41,
                }
            ],
        }
    ],
}

EQUITIES = {
    "content": [
        {
            "secId": "GTCO",
            "secDesc": "GUARANTY TRUST HOLDING",
            "marketCode": "NGX",
            "currency": "NGN",
            "price": 70.0,
            "type": "EQUITY",
            "id": "sec-gtco",
        }
    ]
}


def test_parser_accounts_holdings_instruments_deposit_fallback():
    accts = parser.accounts_from_list([ACCOUNT], provider_name="PAC Securities")
    assert accts[0].external_account_id == "acct-1"
    assert accts[0].cash_balance == Decimal("584.33")
    holdings = parser.holdings_from_valuation(VALUATION, account_id="acct-1")
    assert holdings[0].symbol == "ACCESSCORP" and holdings[0].quantity == Decimal("15")
    inst = parser.instruments_from_equity_page(EQUITIES, market_id="NGX", search="gt", page_no=1, per_page=10)
    assert [i.symbol for i in inst.instruments] == ["GTCO"]
    assert parser.deposit_from_account(ACCOUNT) is None
    fb = parser.deposit_fallback(
        provider_name="PAC Securities",
        trading_account_no="0138060169",
        client_code="0000039001",
        account_name="Test",
    )
    assert fb.provider_reference == "0138060169"


class FakePortal:
    def __init__(self) -> None:
        self.logged_in = False
        self.posts: list[tuple[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/api/portal/tenant-host"):
            return httpx.Response(200, json={"tenantId": "pac-sec"})
        if path.endswith("/api/auth/csrf"):
            return httpx.Response(200, json={"csrfToken": "csrf-1"})
        if path.endswith("/api/auth/callback/credentials"):
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            if form.get("username") == "testuser" and form.get("password") == "pw":
                self.logged_in = True
                return httpx.Response(200, json={"url": "https://pac-sec.portal.prod.mywealthcare.io/dashboard"})
            return httpx.Response(200, json={"url": "https://pac-sec.portal.prod.mywealthcare.io/auth/signin"})
        if path.endswith("/api/auth/session"):
            if not self.logged_in:
                return httpx.Response(200, json={})
            return httpx.Response(
                200,
                json={
                    "user": {
                        "clientId": "client-1",
                        "clientCode": "0000039001",
                        "valuationCurrency": "NGN",
                        "username": "testuser",
                        "clientLabel": "Test User",
                    }
                },
            )
        if "/api/trpc/" in path:
            proc = path.rsplit("/", 1)[-1]
            if request.method == "POST":
                self.posts.append((proc, request.content.decode()))
                body = json.loads(request.content.decode())["0"]["json"]
                if proc == "order.validateOrder":
                    return _trpc({"orderStatus": "PENDING", **body, "id": "ord-pending"})
                if proc == "order.addOrder":
                    return _trpc({**body, "id": "ord-1", "orderNo": "0001", "orderStatus": "PENDING", "filledQty": 0})
                return _trpc({"error": "unexpected post"})
            # GET
            if proc == "invest.getAccountsForClient":
                return _trpc([ACCOUNT])
            if proc == "reports.getClientValuationStatementReport":
                return _trpc(VALUATION)
            if proc == "position.getMarketList":
                return _trpc({"content": [{"marketCode": "NGX", "marketName": "NGX"}]})
            if proc == "position.listEquityByMarketCode":
                return _trpc(EQUITIES)
            if proc == "invest.listAccountCashTransactions":
                return _trpc(
                    {
                        "content": [
                            {
                                "id": "tx1",
                                "type": "DEPOSIT",
                                "amount": 1000,
                                "currency": "NGN",
                                "transDate": "2026-11-18",
                                "transDesc": "Deposit",
                            }
                        ]
                    }
                )
            return httpx.Response(404, json=[{"error": {"json": {"message": f"missing {proc}"}}}])
        return httpx.Response(404, text="nf")


def _trpc(payload):
    return httpx.Response(200, json=[{"result": {"data": {"json": payload}}}])


@pytest.mark.asyncio
async def test_pac_login_portfolio_order():
    fake = FakePortal()
    c = PacSecuritiesConnector()
    c.transport = httpx.MockTransport(fake)
    auth = await c.authenticate({"username": "testuser", "password": "pw"})
    assert auth.success and auth.session_metadata["client_id"] == "client-1"
    accts = await c.get_accounts()
    assert accts[0].cash_balance == Decimal("584.33")
    holdings = await c.get_holdings(accts[0])
    assert holdings[0].symbol == "ACCESSCORP"
    summary = await c.get_portfolio_summary(accts[0])
    assert summary.total_market_value == Decimal("967.58")
    txns = await c.get_transactions(accts[0])
    assert txns[0].total_amount == Decimal("1000")
    dep = await c.get_deposit_instructions()
    assert dep.provider_reference == "0138060169"
    markets = await c.list_markets()
    assert markets[0].market_id == "NGX"
    inst = await c.list_instruments(search="GT")
    assert inst.instruments[0].symbol == "GTCO"
    res = await c.place_order(
        OrderRequest(side=OrderSide.BUY, symbol="GTCO", quantity=Decimal("1"), order_type=OrderType.MARKET)
    )
    assert res.status == "submitted" and res.external_order_id == "ord-1"
    assert any(p == "order.validateOrder" for p, _ in fake.posts)
    assert any(p == "order.addOrder" for p, _ in fake.posts)
    await c.disconnect()


@pytest.mark.asyncio
async def test_pac_bad_password():
    fake = FakePortal()
    c = PacSecuritiesConnector()
    c.transport = httpx.MockTransport(fake)
    auth = await c.authenticate({"username": "testuser", "password": "wrong"})
    assert auth.success is False
    await c.disconnect()
