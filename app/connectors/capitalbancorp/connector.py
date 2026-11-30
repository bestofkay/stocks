"""Capital Bancorp TradePal connector (Blazor InfoWARE).

Implementation status: OPERATIONAL (live-verified 2026-11-23)
-------------------------------------------------------------
Playwright login at /Bancorp_TradePal/login with TradePal UserID
(``m_eBiz_Auth.CustAID``) + password. Dashboard scrape supplies
accounts, cash, holdings table, and portfolio summary. Empty
portfolios are valid. Orders/deposits not yet wired (sidebar Trade /
Deposit Funds pages still pending live capture).
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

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
    NormalizedTransaction,
    PortfolioSummary,
    ProviderMetadata,
)
from app.connectors.registry import register_connector
from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode

from . import parser, selectors

logger = logging.getLogger(__name__)


def _host_allowed(url: str) -> bool:
    return (urlparse(url).hostname or "").lower() in selectors.APPROVED_DOMAINS


@register_connector("capitalbancorp")
class CapitalBancorpConnector(BrokerConnector):
    provider_id = "capitalbancorp"
    provider_name = "Capital Bancorp (TradePal)"

    def __init__(self) -> None:
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._authenticated = False
        self._user_id: str | None = None
        self._dashboard_text: str | None = None

    @classmethod
    def metadata(cls) -> ProviderMetadata:
        return ProviderMetadata(
            provider_id="capitalbancorp",
            provider_name="Capital Bancorp (TradePal)",
            connector_type=ConnectorType.BROWSER_AUTOMATION,
            implementation_status=ImplementationStatus.OPERATIONAL,
            auth_methods=[AuthMethod.USERNAME_PASSWORD],
            required_credential_fields=[
                CredentialField(
                    name="username",
                    label="TradePal UserID",
                    field_type="string",
                    required=True,
                    secret=False,
                    description="Numeric TradePal UserID (e.g. 100000001), not email",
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
            approved_domains=sorted(selectors.APPROVED_DOMAINS),
            notes=(
                "Playwright login on Bancorp TradePal; dashboard scrape for sync. Caveats: "
                + "; ".join(selectors.INTEGRATION_BLOCKERS)
            ),
            operational=True,
        )

    async def authenticate(self, credentials: dict[str, Any], options: dict[str, Any] | None = None) -> AuthResult:
        options = options or {}
        user = (credentials.get("username") or credentials.get("email") or "").strip()
        password = credentials.get("password") or ""
        if not user or not password:
            return AuthResult(success=False, status="failed", message="TradePal UserID and password are required")
        try:
            await self._ensure_browser(headless=options.get("headless"))
            assert self._page is not None
            await self._goto(selectors.LOGIN_URL)
            await self._page.wait_for_selector(selectors.USER_INPUT, timeout=90000)
            await self._page.fill(selectors.USER_INPUT, user)
            await self._page.fill(selectors.PASS_INPUT, password)
            await self._page.click(selectors.LOGIN_BUTTON)

            # Success lands on /dashboard; failures stay on /login with an alert.
            try:
                await self._page.wait_for_url("**/dashboard**", timeout=45000)
            except Exception:
                pass
            await self._page.wait_for_timeout(2000)

            text = await self._page.locator("body").inner_text()
            err = parser.login_error_from_text(text)
            on_login = "/login" in (self._page.url or "").lower()
            if err or (on_login and await self._page.locator(selectors.USER_INPUT).count()):
                return AuthResult(
                    success=False,
                    status="failed",
                    message=err or "Authentication failed. Check TradePal UserID/password.",
                )

            self._user_id = user
            self._authenticated = True
            self._dashboard_text = text
            name = parser.welcome_name(text)
            return AuthResult(
                success=True,
                status="authenticated",
                message="Authenticated successfully",
                session_metadata={
                    "auth_mode": "password",
                    "url": self._page.url,
                    "user_id": user,
                    "customer_name": name,
                },
            )
        except AppError:
            raise
        except Exception as exc:
            logger.exception("capitalbancorp authenticate failed")
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "Capital Bancorp TradePal authentication failed due to a provider or browser error",
                status_code=503,
            ) from exc

    async def get_accounts(self) -> list[NormalizedAccount]:
        self._require_auth()
        text = await self._dashboard()
        return parser.accounts_from_dashboard(text, user_id=self._user_id)

    async def get_holdings(self, account: NormalizedAccount) -> list[NormalizedHolding]:
        self._require_auth()
        text = await self._dashboard()
        return parser.holdings_from_dashboard(text)

    async def get_cash_balance(self, account: NormalizedAccount) -> Decimal | None:
        self._require_auth()
        text = await self._dashboard()
        return parser.cash_from_dashboard(text)

    async def get_portfolio_summary(self, account: NormalizedAccount) -> PortfolioSummary | None:
        self._require_auth()
        text = await self._dashboard()
        cash = parser.cash_from_dashboard(text)
        return parser.summary_from_dashboard(text, cash=cash)

    async def get_transactions(self, account: NormalizedAccount) -> list[NormalizedTransaction]:
        return []

    async def test_connection(self) -> AuthResult:
        try:
            await self._ensure_browser(headless=True)
            assert self._page is not None
            await self._goto(selectors.LOGIN_URL)
            await self._page.wait_for_selector(selectors.USER_INPUT, timeout=90000)
            return AuthResult(success=True, status="authenticated", message="TradePal login page reachable")
        except Exception:
            logger.exception("capitalbancorp test_connection failed")
            return AuthResult(success=False, status="failed", message="Unable to reach Capital Bancorp TradePal")
        finally:
            await self.disconnect()

    async def disconnect(self) -> None:
        self._authenticated = False
        self._dashboard_text = None
        self._user_id = None
        for closer in (self._context, self._browser):
            if closer is not None:
                try:
                    await closer.close()
                except Exception:
                    logger.exception("Error closing capitalbancorp browser resource")
        self._page = None
        self._context = None
        self._browser = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                logger.exception("Error stopping capitalbancorp playwright")
            self._playwright = None

    def _require_auth(self) -> None:
        if not self._authenticated or self._page is None:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Not authenticated with Capital Bancorp TradePal", status_code=401)

    async def _dashboard(self) -> str:
        assert self._page is not None
        if self._dashboard_text and "Welcome" in self._dashboard_text:
            return self._dashboard_text
        if "/dashboard" not in (self._page.url or "").lower():
            await self._goto(selectors.DASHBOARD_URL)
            await self._page.wait_for_timeout(2500)
        # Wait for balance section to render.
        try:
            await self._page.wait_for_selector("text=Your Balance Details", timeout=30000)
        except Exception:
            pass
        self._dashboard_text = await self._page.locator("body").inner_text()
        return self._dashboard_text

    async def _ensure_browser(self, headless: bool | None = None) -> None:
        if self._page is not None:
            return
        from playwright.async_api import async_playwright

        settings = get_settings()
        self._playwright = await async_playwright().start()
        launch_headless = settings.playwright_headless if headless is None else bool(headless)
        self._browser = await self._playwright.chromium.launch(headless=launch_headless)
        self._context = await self._browser.new_context(
            viewport={"width": 1400, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
            ),
        )
        self._page = await self._context.new_page()

    async def _goto(self, url: str) -> None:
        if not _host_allowed(url):
            raise AppError(ErrorCode.PROVIDER_UNAVAILABLE, "URL not on Capital Bancorp allow-list", status_code=502)
        assert self._page is not None
        await self._page.goto(url, wait_until="domcontentloaded", timeout=120000)
