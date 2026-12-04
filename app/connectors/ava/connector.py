"""AVA Securities Limited portal connector.

Implementation status: OPERATIONAL (live-verified 2026-11-23)
-------------------------------------------------------------
Oracle APEX 24.2 / ORDS at https://invest.avacapitalplcgroup.com.
Portfolio sync is read-only. Order entry and bank-deposit details were not
on a page this connector can read.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

import httpx

from app.connectors.base import BrokerConnector
from app.connectors.models import (
    AuthMethod,
    AuthResult,
    ConnectorType,
    CredentialField,
    DataCapability,
    ImplementationStatus,
    NormalizedAccount,
    NormalizedHolding,
    PortfolioSummary,
    ProviderMetadata,
)
from app.connectors.http_guard import host_guard_hook
from app.connectors.registry import register_connector
from app.core.errors import AppError, ErrorCode

from . import parser

logger = logging.getLogger(__name__)

ORIGIN = "https://invest.avacapitalplcgroup.com"
APPROVED_DOMAINS: frozenset[str] = frozenset({"invest.avacapitalplcgroup.com"})
_PORTAL = "/ords/r/avaweb/portal13001155"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def _host_allowed(url: str) -> bool:
    return (urlparse(url).hostname or "").lower() in APPROVED_DOMAINS


@register_connector("ava")
class AvaConnector(BrokerConnector):
    provider_id = "ava"
    provider_name = "AVA Securities Limited"

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._snapshot: dict[str, Any] | None = None
        self._logout_path: str | None = None

    @classmethod
    def metadata(cls) -> ProviderMetadata:
        return ProviderMetadata(
            provider_id="ava",
            provider_name="AVA Securities Limited",
            connector_type=ConnectorType.AUTHENTICATED_HTTP,
            implementation_status=ImplementationStatus.OPERATIONAL,
            auth_methods=[AuthMethod.USERNAME_PASSWORD],
            required_credential_fields=[
                CredentialField(
                    name="username",
                    label="User Id",
                    field_type="string",
                    required=True,
                    secret=False,
                    description="User Id on invest.avacapitalplcgroup.com",
                ),
                CredentialField(
                    name="password",
                    label="Password",
                    field_type="password",
                    required=True,
                    secret=True,
                ),
            ],
            optional_credential_fields=[],
            mfa_supported=False,
            capabilities=[
                DataCapability.ACCOUNTS,
                DataCapability.HOLDINGS,
                DataCapability.CASH_BALANCE,
                DataCapability.PORTFOLIO_SUMMARY,
            ],
            approved_domains=sorted(APPROVED_DOMAINS),
            notes=(
                "Oracle APEX portal. Symbol quantity comes from the valuation PDF "
                "(previous business day) and market value is overlaid from the live "
                "dashboard chart. Bank deposit details and order entry are not read."
            ),
            operational=True,
        )

    async def authenticate(
        self,
        credentials: dict[str, Any],
        options: dict[str, Any] | None = None,
    ) -> AuthResult:
        del options
        username = str(credentials.get("username") or "").strip()
        password = str(credentials.get("password") or "")
        if not username or not password:
            return AuthResult(success=False, status="failed", message="User Id and password are required")
        await self.disconnect()
        self._client = httpx.AsyncClient(
            base_url=ORIGIN,
            headers={"User-Agent": _USER_AGENT},
            follow_redirects=True,
            timeout=60,
            event_hooks={"request": [host_guard_hook(_host_allowed, self.provider_name)]},
        )
        try:
            login_page = await self._client.get("/ords/f?p=1300:LOGIN_DESKTOP")
            login_page.raise_for_status()
            try:
                instance, form = parser.login_form(login_page.text, username, password)
            except ValueError as exc:
                raise AppError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    "AVA login page could not be read",
                    status_code=503,
                ) from exc
            accept = await self._client.post(
                f"/ords/wwv_flow.accept?p_context=portal13001155/login_desktop/{instance}",
                data=form,
            )
            accept.raise_for_status()
            try:
                redirect = accept.json().get("redirectURL") or ""
            except json.JSONDecodeError:
                redirect = ""
            if not redirect:
                return AuthResult(success=False, status="failed", message="AVA rejected the User Id or password")
            dashboard = await self._client.get(redirect)
            dashboard.raise_for_status()
            self._snapshot = await self._load_snapshot(dashboard.text, str(dashboard.url))
        except AppError:
            await self.disconnect()
            raise
        except httpx.TimeoutException as exc:
            await self.disconnect()
            raise AppError(ErrorCode.AUTHENTICATION_TIMEOUT, "AVA authentication timed out", status_code=503) from exc
        except httpx.HTTPError as exc:
            await self.disconnect()
            raise AppError(ErrorCode.PROVIDER_UNAVAILABLE, "AVA portal could not be reached", status_code=503) from exc
        if not self._snapshot.get("client_id"):
            await self.disconnect()
            return AuthResult(success=False, status="failed", message="AVA session did not open the portfolio")
        return AuthResult(success=True, status="authenticated", message="Signed in to AVA Securities")

    async def get_accounts(self) -> list[NormalizedAccount]:
        snap = self._require_snapshot()
        return [
            NormalizedAccount(
                external_account_id=snap["client_id"],
                account_name=snap["client_name"] or "AVA Securities",
                account_type="brokerage",
                currency="NGN",
                cash_balance=snap["cash"],
            )
        ]

    async def get_holdings(self, account: NormalizedAccount) -> list[NormalizedHolding]:
        del account
        snap = self._require_snapshot()
        as_of = snap.get("valued_at")
        holdings: list[NormalizedHolding] = []
        for row in snap["positions"]:
            symbol = str(row["symbol"])
            holdings.append(
                NormalizedHolding(
                    symbol=symbol,
                    security_name=symbol,
                    asset_type="equity",
                    quantity=row.get("quantity") if isinstance(row.get("quantity"), Decimal) else None,
                    average_cost=row.get("average_cost") if isinstance(row.get("average_cost"), Decimal) else None,
                    cost_basis=row.get("cost_basis") if isinstance(row.get("cost_basis"), Decimal) else None,
                    current_price=row.get("price") if isinstance(row.get("price"), Decimal) else None,
                    market_value=row.get("market_value") if isinstance(row.get("market_value"), Decimal) else None,
                    unrealized_pnl=row.get("unrealized_pnl") if isinstance(row.get("unrealized_pnl"), Decimal) else None,
                    currency="NGN",
                    valuation_timestamp=datetime.now(timezone.utc) if row.get("live") else as_of,
                )
            )
        if holdings:
            return holdings
        equity = snap.get("equity_value")
        if isinstance(equity, Decimal):
            return [
                NormalizedHolding(
                    security_name="Equities",
                    asset_type="equity",
                    market_value=equity,
                    currency="NGN",
                    valuation_timestamp=datetime.now(timezone.utc),
                )
            ]
        return []

    async def get_cash_balance(self, account: NormalizedAccount) -> Decimal | None:
        del account
        return self._require_snapshot().get("cash")

    async def get_portfolio_summary(self, account: NormalizedAccount) -> PortfolioSummary | None:
        del account
        snap = self._require_snapshot()
        cash = snap.get("cash")
        equity_value = _sum_decimal(row.get("market_value") for row in snap["positions"])
        if equity_value is None:
            equity_value = snap.get("equity_value") if isinstance(snap.get("equity_value"), Decimal) else None
        cost = _sum_decimal(row.get("cost_basis") for row in snap["positions"])
        total = None
        if isinstance(equity_value, Decimal) or isinstance(cash, Decimal):
            total = (equity_value or Decimal("0")) + (cash or Decimal("0"))
        pnl = None
        if isinstance(equity_value, Decimal) and isinstance(cost, Decimal):
            pnl = equity_value - cost
        return PortfolioSummary(
            total_market_value=total,
            total_cost_basis=cost,
            cash_value=cash if isinstance(cash, Decimal) else None,
            unrealized_pnl=pnl,
            currency="NGN",
            valuation_timestamp=datetime.now(timezone.utc),
            valuation_source="calculated",
        )

    async def disconnect(self) -> None:
        client = self._client
        logout = self._logout_path
        self._client = None
        self._snapshot = None
        self._logout_path = None
        if client is None:
            return
        try:
            if logout:
                await client.get(logout)
        except httpx.HTTPError:
            logger.debug("AVA logout request failed", exc_info=True)
        finally:
            await client.aclose()

    def _require_snapshot(self) -> dict[str, Any]:
        if self._snapshot is None or self._client is None:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Not authenticated with AVA Securities", status_code=401)
        return self._snapshot

    async def _load_snapshot(self, dashboard_html: str, dashboard_url: str) -> dict[str, Any]:
        logout = re.search(r'href="(/ords/r/avaweb/portal13001155/199\?session=\d+)"', dashboard_html)
        self._logout_path = logout.group(1) if logout else None
        client_id, client_name = parser.client_identity(dashboard_html)
        rows = parser.content_rows(dashboard_html)
        cash_rows = [(row["title"], row["description"], parser.money(row["misc"])) for row in rows if row["title"].isdigit()]
        equity_row = next((row for row in rows if row["title"].lower() == "equities"), None)
        equity_value = parser.money(equity_row["misc"]) if equity_row else None
        cash = await self._available_cash(dashboard_url)
        if cash is None:
            amounts = [amount for _number, _name, amount in cash_rows if amount is not None]
            cash = sum(amounts, Decimal("0")) if amounts else None

        live: dict[str, Decimal] = {}
        for _region, ajax_id in parser.ajax_ids(dashboard_html, "jetChart.init"):
            payload = await self._plugin(dashboard_html, ajax_id, {})
            for name, value in parser.chart_series(payload):
                if name.lower() != "cash":
                    live[name.upper()] = value

        positions: list[dict[str, Any]] = []
        valued_at = None
        market_href = parser.portal_href(dashboard_html, "market-accounts")
        if market_href:
            market = await self._client.get(market_href)
            if market.status_code == 200 and "Login Page" not in market.text[:500]:
                _region, ajax_id, worksheet, report = parser.interactive_report(market.text)
                if ajax_id and worksheet and report:
                    grid = await self._plugin(
                        market.text,
                        ajax_id,
                        {
                            "p_widget_name": "worksheet",
                            "p_widget_mod": "PULL",
                            "p_widget_num_return": "50",
                            "x01": worksheet,
                            "x02": report,
                            "x11": "false",
                        },
                    )
                    for row in parser.irr_rows(grid):
                        value = parser.money(row.get("Market Value", ""))
                        if value is not None:
                            equity_value = value
                    report_href = re.search(r'href="([^"]*valuation-report[^"]*)"', grid)
                    if report_href:
                        valued_at, positions = await self._valuation(parser.decode_js_escapes(report_href.group(1)))

        positions = parser.overlay_live_prices(positions, live)
        if not positions and live:
            positions = parser.overlay_live_prices([], live)
        return {
            "client_id": client_id,
            "client_name": client_name,
            "cash": cash,
            "equity_value": equity_value,
            "positions": positions,
            "valued_at": valued_at,
        }

    async def _available_cash(self, dashboard_url: str) -> Decimal | None:
        session = re.search(r"session=(\d+)", dashboard_url)
        if not session or self._client is None:
            return None
        page = await self._client.get(f"{_PORTAL}/cash-accounts?clear=2000000&session={session.group(1)}")
        if page.status_code != 200:
            return None
        return parser.money(parser.hidden_value(page.text, "P2000000_AVL_VAL"))

    async def _valuation(self, href: str) -> tuple[datetime | None, list[dict[str, Any]]]:
        assert self._client is not None
        page = await self._client.get(href)
        if page.status_code != 200:
            return None, []
        blob = re.search(r'src="([^"]*display_blob_file_usr[^"]*)"', page.text)
        if not blob:
            return None, []
        file_resp = await self._client.get(parser.decode_js_escapes(blob.group(1)))
        if file_resp.status_code != 200 or not file_resp.content.startswith(b"%PDF"):
            return None, []
        as_of, rows = parser.valuation_positions(parser.pdf_tokens(file_resp.content))
        return as_of, rows

    async def _plugin(self, page_html: str, ajax_id: str, extra: dict[str, str]) -> str:
        assert self._client is not None
        meta = parser.page_meta(page_html)
        data = {
            "p_flow_id": "1300",
            "p_flow_step_id": meta["step"],
            "p_instance": meta["instance"],
            "p_debug": "",
            "p_request": "PLUGIN=" + ajax_id,
            "p_json": json.dumps({"pageItems": None, "salt": meta["salt"]}, separators=(",", ":")),
        }
        data.update(extra)
        response = await self._client.post("/ords/wwv_flow.ajax?p_context=" + meta["context"], data=data)
        if response.status_code != 200:
            logger.warning("AVA plugin request failed with HTTP %s", response.status_code)
            return ""
        return response.text


def _sum_decimal(values) -> Decimal | None:
    numbers = [value for value in values if isinstance(value, Decimal)]
    if not numbers:
        return None
    return sum(numbers, Decimal("0"))
