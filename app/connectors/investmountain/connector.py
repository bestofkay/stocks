"""InvestMountain (Tradebook) authenticated-HTTP connector.

Implementation status: OPERATIONAL (live-verified 2026-11-23)
-------------------------------------------------------------
ASP.NET Boilerplate TokenAuth against investmountain.com:21021,
CSCS balance/holdings/valuation, NGX security lists, fee preview, and
SendNewOrder observed via an authorized Tradebook session.
Funding has no VNUBAN API — manual desk transfer with CSCS reference.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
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
    DepositInstructions,
    ImplementationStatus,
    InstrumentListResult,
    MarketInfo,
    NormalizedAccount,
    NormalizedHolding,
    NormalizedTransaction,
    OrderRequest,
    OrderResult,
    OrderType,
    PortfolioSummary,
    ProviderMetadata,
)
from app.connectors.http_guard import host_guard_hook
from app.connectors.registry import register_connector
from app.core.errors import AppError, ErrorCode

from . import api_paths, parser

logger = logging.getLogger(__name__)

SESSION_KEY = "api_session"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)


def _host_allowed(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return bool(host) and host in api_paths.APPROVED_DOMAINS


@register_connector("investmountain")
class InvestMountainConnector(BrokerConnector):
    provider_id = "investmountain"
    provider_name = "InvestMountain"

    transport: httpx.AsyncBaseTransport | None = None

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._token: str | None = None
        self._expires_at: datetime | None = None
        self._authenticated = False
        self._user: dict[str, Any] = {}
        self._session_raw: dict[str, Any] = {}
        self._cscs_accounts: list[str] = []
        self._balances: dict[str, Decimal | None] = {}
        self._securities: list[dict[str, Any]] | None = None
        self._stats_by_id: dict[str, dict[str, Any]] | None = None
        self._password_creds: dict[str, str] | None = None

    @classmethod
    def metadata(cls) -> ProviderMetadata:
        return ProviderMetadata(
            provider_id="investmountain",
            provider_name="InvestMountain",
            connector_type=ConnectorType.AUTHENTICATED_HTTP,
            implementation_status=ImplementationStatus.OPERATIONAL,
            auth_methods=[AuthMethod.USERNAME_PASSWORD],
            required_credential_fields=[
                CredentialField(
                    name="username",
                    label="Email or username",
                    field_type="string",
                    required=True,
                    secret=False,
                    description="Same identifier used on investmountain.com Tradebook",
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
                DataCapability.DEPOSIT_INSTRUCTIONS,
                DataCapability.ORDERS,
                DataCapability.INSTRUMENTS,
            ],
            approved_domains=sorted(api_paths.APPROVED_DOMAINS),
            notes=(
                "Authenticated HTTP against investmountain.com:21021 (ABP Bearer TokenAuth). "
                "Caveats: " + "; ".join(api_paths.INTEGRATION_BLOCKERS)
            ),
            operational=True,
        )

    # ---------------------------------------------------------------- auth

    async def authenticate(
        self,
        credentials: dict[str, Any],
        options: dict[str, Any] | None = None,
    ) -> AuthResult:
        options = options or {}
        username = (credentials.get("username") or credentials.get("email") or "").strip()
        password = credentials.get("password") or ""
        if username and password:
            self._password_creds = {"username": username, "password": password}

        session = (options.get(SESSION_KEY) if isinstance(options.get(SESSION_KEY), dict) else None) or {}
        if session.get("token"):
            self._token = str(session["token"])
            exp = session.get("expires_at")
            if isinstance(exp, str):
                try:
                    self._expires_at = datetime.fromisoformat(exp)
                except ValueError:
                    self._expires_at = None
            try:
                await self._ensure_client()
                await self._ensure_fresh_token()
                await self._load_session()
                self._authenticated = True
                return self._auth_success("Authenticated via stored InvestMountain session", "session")
            except Exception:
                logger.info("investmountain stored session invalid; falling back to password login")

        if not username or not password:
            return AuthResult(
                success=False,
                status="failed",
                message="Email/username and password are required",
            )

        try:
            await self._ensure_client()
            assert self._client is not None
            resp = await self._client.post(
                api_paths.AUTHENTICATE,
                json={
                    "userNameOrEmailAddress": username,
                    "password": password,
                    "rememberClient": True,
                },
                headers=self._json_headers(auth=False),
            )
            body = resp.json() if resp.content else {}
            if resp.status_code >= 400 or not isinstance(body, dict) or not body.get("success"):
                msg = None
                if isinstance(body, dict):
                    err = body.get("error")
                    if isinstance(err, dict):
                        msg = err.get("message")
                    msg = msg or body.get("message")
                return AuthResult(
                    success=False,
                    status="failed",
                    message=str(msg or f"Login failed (HTTP {resp.status_code})"),
                )
            result = body.get("result") if isinstance(body.get("result"), dict) else {}
            token = result.get("accessToken")
            if not token:
                return AuthResult(success=False, status="failed", message="Login response missing accessToken")
            self._apply_token(str(token), result.get("expireInSeconds"))
            await self._load_session()
            self._authenticated = True
            return self._auth_success("Authenticated successfully", "password")
        except httpx.TimeoutException as exc:
            raise AppError(
                ErrorCode.AUTHENTICATION_TIMEOUT,
                "InvestMountain authentication timed out",
                status_code=503,
            ) from exc
        except AppError:
            raise
        except Exception as exc:
            logger.exception("investmountain authenticate failed")
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "Authentication attempt failed due to a provider or network error",
                status_code=503,
            ) from exc

    def _apply_token(self, access: str, expires_in: Any) -> None:
        self._token = access
        try:
            seconds = int(expires_in) if expires_in is not None else 86400
        except (TypeError, ValueError):
            seconds = 86400
        self._expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(60, seconds - 120))

    def _auth_success(self, message: str, mode: str) -> AuthResult:
        return AuthResult(
            success=True,
            status="authenticated",
            message=message,
            session_metadata={
                "auth_mode": mode,
                "user_id": self._user.get("id"),
                "username": self._user.get("userName"),
                "cscs_accounts": list(self._cscs_accounts),
            },
            options_patch={SESSION_KEY: self._session_blob()},
        )

    def _session_blob(self) -> dict[str, Any]:
        return {
            "token": self._token,
            "expires_at": self._expires_at.isoformat() if self._expires_at else None,
            "user": {
                "id": self._user.get("id"),
                "userName": self._user.get("userName"),
                "name": self._user.get("name"),
                "surname": self._user.get("surname"),
                "emailAddress": self._user.get("emailAddress"),
            },
            "cscs_accounts": list(self._cscs_accounts),
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }

    async def _load_session(self) -> None:
        body = await self._api("GET", api_paths.SESSION)
        if not isinstance(body, dict) or not body.get("success"):
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "InvestMountain session unavailable", status_code=401)
        self._session_raw = body
        result = body.get("result") if isinstance(body.get("result"), dict) else {}
        user = result.get("user") if isinstance(result.get("user"), dict) else {}
        if not user:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "InvestMountain session missing user", status_code=401)
        self._user = user
        self._cscs_accounts = parser.cscs_accounts_from_session(body)
        if not self._cscs_accounts:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                "No CSCS trading account linked to this InvestMountain user",
                status_code=422,
            )

    # -------------------------------------------------------------- portfolio

    async def get_accounts(self) -> list[NormalizedAccount]:
        self._require_auth()
        balances: dict[str, Decimal | None] = {}
        for cscs in self._cscs_accounts:
            balances[cscs] = await self._balance_cached(cscs)
        return parser.accounts_from_trading(
            self._cscs_accounts,
            balances=balances,
            display_name=parser.user_display_name(self._session_raw),
        )

    async def get_holdings(self, account: NormalizedAccount) -> list[NormalizedHolding]:
        self._require_auth()
        cscs = account.external_account_id
        valuation = await self._api(
            "GET",
            api_paths.VALUATION,
            params={"cscsAcct": cscs},
        )
        rows = valuation.get("result") if isinstance(valuation, dict) else None
        holdings = parser.holdings_from_valuation(rows if isinstance(rows, list) else [])
        if holdings:
            return holdings
        holding_body = await self._api(
            "GET",
            api_paths.HOLDINGS,
            params={"cscsAcct": cscs},
        )
        hrows = holding_body.get("result") if isinstance(holding_body, dict) else None
        return parser.holdings_from_holding_rows(hrows if isinstance(hrows, list) else [])

    async def get_cash_balance(self, account: NormalizedAccount) -> Decimal | None:
        self._require_auth()
        return await self._balance_cached(account.external_account_id)

    async def get_portfolio_summary(self, account: NormalizedAccount) -> PortfolioSummary | None:
        self._require_auth()
        cash = await self._balance_cached(account.external_account_id)
        valuation = await self._api(
            "GET",
            api_paths.VALUATION,
            params={"cscsAcct": account.external_account_id},
        )
        rows = valuation.get("result") if isinstance(valuation, dict) else None
        return parser.summary_from_valuation(rows if isinstance(rows, list) else [], cash=cash)

    async def get_transactions(self, account: NormalizedAccount) -> list[NormalizedTransaction]:
        return []

    async def _balance_cached(self, cscs: str) -> Decimal | None:
        if cscs in self._balances:
            return self._balances[cscs]
        body = await self._api("GET", api_paths.BALANCE, params={"cscsAccount": cscs})
        cash = parser.cash_from_balance(body if isinstance(body, dict) else None)
        self._balances[cscs] = cash
        return cash

    # --------------------------------------------------------------- deposits

    async def get_deposit_instructions(self) -> DepositInstructions:
        self._require_auth()
        cscs = self._cscs_accounts[0] if self._cscs_accounts else None
        return parser.deposit_fallback(
            provider_name=self.provider_name,
            cscs_account=cscs,
            account_name=parser.user_display_name(self._session_raw),
        )

    # ---------------------------------------------------------- instruments

    async def list_markets(self) -> list[MarketInfo]:
        self._require_auth()
        return [MarketInfo(market_id="NGX", name="Nigerian Exchange (NGX)", currency="NGN")]

    async def list_instruments(
        self,
        *,
        market_id: str | None = None,
        search: str | None = None,
        page: int = 1,
        per_page: int = 100,
    ) -> InstrumentListResult:
        self._require_auth()
        rows = await self._all_securities()
        stats = await self._all_stats()
        return parser.instruments_from_securities(
            rows,
            stats_by_id=stats,
            search=search,
            page=page,
            per_page=per_page,
        )

    async def _all_securities(self) -> list[dict[str, Any]]:
        if self._securities is not None:
            return self._securities
        body = await self._api("GET", api_paths.SECURITY_LISTS)
        result = body.get("result") if isinstance(body, dict) else None
        items = result.get("items") if isinstance(result, dict) else None
        self._securities = [r for r in items if isinstance(r, dict)] if isinstance(items, list) else []
        return self._securities

    async def _all_stats(self) -> dict[str, dict[str, Any]]:
        if self._stats_by_id is not None:
            return self._stats_by_id
        body = await self._api("GET", api_paths.MARKET_STATS, allow_error=True)
        result = body.get("result") if isinstance(body, dict) else None
        items = result.get("items") if isinstance(result, dict) else None
        out: dict[str, dict[str, Any]] = {}
        if isinstance(items, list):
            for row in items:
                if not isinstance(row, dict):
                    continue
                sid = str(row.get("securityID") or "").strip().upper()
                if sid:
                    out[sid] = row
        self._stats_by_id = out
        return out

    # ----------------------------------------------------------------- orders

    async def place_order(self, order: OrderRequest) -> OrderResult:
        self._require_auth()
        symbol = (order.symbol or "").strip().upper()
        if not symbol:
            raise AppError(ErrorCode.VALIDATION_ERROR, "symbol is required", status_code=422)
        if order.quantity is None or order.quantity <= 0:
            raise AppError(ErrorCode.VALIDATION_ERROR, "quantity (shares) must be positive", status_code=422)
        is_limit = order.order_type == OrderType.LIMIT
        if is_limit and (order.limit_price is None or order.limit_price <= 0):
            raise AppError(ErrorCode.VALIDATION_ERROR, "limit_price is required for limit orders", status_code=422)

        cscs_raw = str(order.account_external_id) if order.account_external_id else (
            self._cscs_accounts[0] if self._cscs_accounts else ""
        )
        if not cscs_raw:
            raise AppError(ErrorCode.VALIDATION_ERROR, "No CSCS account available for trading", status_code=422)
        # Tradebook normalizes CSCS to 10 digits (e.g. 138059407 → 0138059407).
        cscs = cscs_raw.zfill(10) if cscs_raw.isdigit() else cscs_raw

        sec = parser.find_security(await self._all_securities(), symbol)
        if not sec:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"Symbol {symbol} not found on InvestMountain security list",
                status_code=422,
            )

        side_code = api_paths.SIDE_BUY if order.side.value.lower() == "buy" else api_paths.SIDE_SELL
        type_code = api_paths.ORDER_TYPE_LIMIT if is_limit else api_paths.ORDER_TYPE_MARKET
        price = float(order.limit_price) if is_limit and order.limit_price is not None else 0.0
        volume = float(order.quantity)

        # Fee / sufficiency preview (same call the SPA makes before submit).
        summary = await self._api(
            "GET",
            api_paths.ORDER_SUMMARY,
            params={
                "Security": symbol,
                "Volume": volume,
                "Side": side_code,
                "OrderType": type_code,
                "Account": cscs,
                "Price": price,
            },
            allow_error=True,
        )
        if isinstance(summary, dict) and summary.get("success"):
            result = summary.get("result") if isinstance(summary.get("result"), dict) else {}
            if isinstance(result, dict) and result.get("sufficient") is False and side_code == api_paths.SIDE_BUY:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    "Insufficient InvestMountain cash balance for this order",
                    status_code=422,
                    details={"broker": summary},
                )

        payload: dict[str, Any] = {
            "security": symbol,
            "orderType": type_code,
            "price": price,
            "volume": volume,
            "account": cscs,
            "side": side_code,
            "securityIDSource": str(sec.get("securityIDSource") or "99"),
            "securitySubType": str(sec.get("securitySubType") or "EQTY"),
            "timeInForce": api_paths.TIF_DAY,
            "advanceMode": False,
            "hiddenQuantity": False,
            "userId": str(self._user.get("id") or ""),
            "username": str(self._user.get("userName") or ""),
        }

        body = await self._api("POST", api_paths.SEND_ORDER, json_body=payload, allow_error=True)
        if not isinstance(body, dict) or not body.get("success"):
            msg = None
            if isinstance(body, dict):
                err = body.get("error")
                if isinstance(err, dict):
                    msg = err.get("message") or err.get("details")
                msg = msg or body.get("message")
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                str(msg or "InvestMountain rejected the order"),
                status_code=422,
                details={"broker": body if isinstance(body, dict) else {}},
            )
        return parser.order_result_from_response(body, side=order.side, symbol=symbol)

    # -------------------------------------------------------------- lifecycle

    async def test_connection(self) -> AuthResult:
        try:
            await self._ensure_client()
            assert self._client is not None
            resp = await self._client.get(
                api_paths.API_CONFIGURATION,
                headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
            )
            ok = resp.status_code < 500
            return AuthResult(
                success=ok,
                status="authenticated" if ok else "failed",
                message="InvestMountain API reachable" if ok else f"HTTP {resp.status_code}",
            )
        except Exception:
            logger.exception("investmountain test_connection failed")
            return AuthResult(success=False, status="failed", message="Unable to reach InvestMountain")
        finally:
            await self.disconnect()

    async def disconnect(self) -> None:
        self._authenticated = False
        self._balances = {}
        self._securities = None
        self._stats_by_id = None
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                logger.exception("Error closing investmountain HTTP client (ignored)")
            finally:
                self._client = None

    # ----------------------------------------------------------------- http

    def _require_auth(self) -> None:
        if not self._authenticated or not self._token:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Not authenticated with InvestMountain", status_code=401)

    async def _ensure_client(self) -> None:
        if self._client is not None:
            return
        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(60.0),
            "follow_redirects": True,
            "event_hooks": {"request": [host_guard_hook(_host_allowed, self.provider_name)]},
            "headers": {"User-Agent": _USER_AGENT},
        }
        if self.transport is not None:
            kwargs["transport"] = self.transport
        self._client = httpx.AsyncClient(**kwargs)

    def _json_headers(self, *, auth: bool = True) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Origin": api_paths.APP_ORIGIN,
            "Referer": f"{api_paths.APP_ORIGIN}/",
            "User-Agent": _USER_AGENT,
            "Abp.TenantId": api_paths.DEFAULT_TENANT_ID,
            ".AspNetCore.Culture": "c=en|uic=en",
        }
        if auth and self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def _ensure_fresh_token(self) -> None:
        if self._expires_at and datetime.now(timezone.utc) < self._expires_at:
            return
        if not self._password_creds:
            # Probe session; if it fails, caller falls back.
            await self._api("GET", api_paths.SESSION)
            return
        assert self._client is not None
        resp = await self._client.post(
            api_paths.AUTHENTICATE,
            json={
                "userNameOrEmailAddress": self._password_creds["username"],
                "password": self._password_creds["password"],
                "rememberClient": True,
            },
            headers=self._json_headers(auth=False),
        )
        body = resp.json() if resp.content else {}
        if resp.status_code >= 400 or not isinstance(body, dict) or not body.get("success"):
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "InvestMountain token refresh failed", status_code=401)
        result = body.get("result") if isinstance(body.get("result"), dict) else {}
        token = result.get("accessToken")
        if not token:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "InvestMountain token refresh missing accessToken", status_code=401)
        self._apply_token(str(token), result.get("expireInSeconds"))

    async def _api(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        allow_error: bool = False,
    ) -> dict[str, Any]:
        if not _host_allowed(url):
            raise AppError(ErrorCode.VALIDATION_ERROR, f"URL host not allowed: {url}", status_code=400)
        await self._ensure_client()
        assert self._client is not None
        await self._ensure_fresh_token()
        resp = await self._client.request(
            method,
            url,
            params=params,
            json=json_body,
            headers=self._json_headers(auth=True),
        )
        try:
            body = resp.json() if resp.content else {}
        except Exception:
            body = {"_text": resp.text[:500]}
        if not isinstance(body, dict):
            body = {"result": body}
        if allow_error:
            return body
        if resp.status_code >= 400 or body.get("success") is False:
            msg = None
            err = body.get("error")
            if isinstance(err, dict):
                msg = err.get("message") or err.get("details")
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE if resp.status_code >= 500 else ErrorCode.VALIDATION_ERROR,
                str(msg or f"InvestMountain API error (HTTP {resp.status_code})"),
                status_code=502 if resp.status_code >= 500 else 422,
                details={"broker": body, "http_status": resp.status_code},
            )
        return body
