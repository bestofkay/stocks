"""Meritrade authenticated-HTTP connector.

Implementation status: OPERATIONAL (live-verified 2026-11-23)
-------------------------------------------------------------
Bearer login against api.meritrade.com, portfolio/holdings/balance,
Paystack-Titan VNUBAN funding, NGX securities, and order validate/submit
observed via an authorized Meritrade web session.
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


@register_connector("meritrade")
class MeritradeConnector(BrokerConnector):
    provider_id = "meritrade"
    provider_name = "Meritrade"

    transport: httpx.AsyncBaseTransport | None = None

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._token: str | None = None
        self._refresh_token: str | None = None
        self._expires_at: datetime | None = None
        self._authenticated = False
        self._user: dict[str, Any] = {}
        self._portfolios: list[dict[str, Any]] | None = None
        self._balances: dict[str, Decimal | None] = {}
        self._securities: list[dict[str, Any]] | None = None
        self._order_terms: list[dict[str, Any]] | None = None
        self._password_creds: dict[str, str] | None = None

    @classmethod
    def metadata(cls) -> ProviderMetadata:
        return ProviderMetadata(
            provider_id="meritrade",
            provider_name="Meritrade",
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
                    description="Same identifier used on app.meritrade.com",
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
                "Authenticated HTTP against api.meritrade.com (Bearer + X-Registration-Key). "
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
            self._refresh_token = str(session["refresh_token"]) if session.get("refresh_token") else None
            exp = session.get("expires_at")
            if isinstance(exp, str):
                try:
                    self._expires_at = datetime.fromisoformat(exp)
                except ValueError:
                    self._expires_at = None
            try:
                await self._ensure_client()
                await self._ensure_fresh_token()
                await self._load_profile()
                self._authenticated = True
                return self._auth_success("Authenticated via stored Meritrade session", "session")
            except Exception:
                logger.info("meritrade stored session invalid; falling back to password login")

        if not username or not password:
            return AuthResult(success=False, status="failed", message="Email/username and password are required")

        try:
            await self._ensure_client()
            assert self._client is not None
            resp = await self._client.post(
                api_paths.LOGIN,
                json={"email": username, "password": password},
                headers=self._json_headers(auth=False),
            )
            body = resp.json() if resp.content else {}
            if resp.status_code >= 400 or not isinstance(body, dict) or not body.get("status"):
                msg = None
                if isinstance(body, dict):
                    msg = body.get("message")
                return AuthResult(
                    success=False,
                    status="failed",
                    message=str(msg or f"Login failed (HTTP {resp.status_code})"),
                )
            data = body.get("data") if isinstance(body.get("data"), dict) else {}
            token = data.get("token")
            if not token:
                return AuthResult(success=False, status="failed", message="Login response missing token")
            self._apply_tokens(str(token), data.get("refresh_token"), data.get("expires_in"))
            user = data.get("user") if isinstance(data.get("user"), dict) else {}
            self._user = user
            self._authenticated = True
            return self._auth_success("Authenticated successfully", "password")
        except httpx.TimeoutException as exc:
            raise AppError(ErrorCode.AUTHENTICATION_TIMEOUT, "Meritrade authentication timed out", status_code=503) from exc
        except AppError:
            raise
        except Exception as exc:
            logger.exception("meritrade authenticate failed")
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "Authentication attempt failed due to a provider or network error",
                status_code=503,
            ) from exc

    def _apply_tokens(self, access: str, refresh: Any, expires_in: Any) -> None:
        self._token = access
        self._refresh_token = str(refresh) if refresh else self._refresh_token
        try:
            seconds = int(expires_in) if expires_in is not None else 3600
        except (TypeError, ValueError):
            seconds = 3600
        self._expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(60, seconds - 60))

    def _auth_success(self, message: str, mode: str) -> AuthResult:
        return AuthResult(
            success=True,
            status="authenticated",
            message=message,
            session_metadata={
                "auth_mode": mode,
                "user_id": self._user.get("id"),
                "username": self._user.get("username"),
                "zanibal_id": self._user.get("zanibal_id"),
            },
            options_patch={SESSION_KEY: self._session_blob()},
        )

    def _session_blob(self) -> dict[str, Any]:
        return {
            "token": self._token,
            "refresh_token": self._refresh_token,
            "expires_at": self._expires_at.isoformat() if self._expires_at else None,
            "user": {
                "id": self._user.get("id"),
                "username": self._user.get("username"),
                "first_name": self._user.get("first_name"),
                "last_name": self._user.get("last_name"),
                "zanibal_id": self._user.get("zanibal_id"),
            },
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }

    async def _load_profile(self) -> None:
        body = await self._api("GET", api_paths.PROFILE)
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Meritrade profile unavailable", status_code=401)
        user = data.get("user") if isinstance(data.get("user"), dict) else data
        if not isinstance(user, dict):
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Meritrade profile missing user", status_code=401)
        self._user = user

    # -------------------------------------------------------------- portfolio

    async def get_accounts(self) -> list[NormalizedAccount]:
        self._require_auth()
        rows = await self._portfolios_cached()
        balances: dict[str, Decimal | None] = {}
        for row in rows:
            pid = row.get("portfolio_id")
            if pid is None:
                continue
            bal = await self._balance_cached(str(pid))
            balances[str(pid)] = bal
        return parser.accounts_from_portfolio(rows, balances=balances)

    async def get_holdings(self, account: NormalizedAccount) -> list[NormalizedHolding]:
        self._require_auth()
        body = await self._api("GET", api_paths.holdings(account.external_account_id))
        data = body.get("data") if isinstance(body, dict) else None
        rows = data.get("holdings") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            # Fallback: embedded holdings on portfolio list
            for row in await self._portfolios_cached():
                if str(row.get("portfolio_id")) == account.external_account_id:
                    rows = row.get("holdings") if isinstance(row.get("holdings"), list) else []
                    break
        return parser.holdings_from_rows(rows if isinstance(rows, list) else [])

    async def get_cash_balance(self, account: NormalizedAccount) -> Decimal | None:
        self._require_auth()
        return await self._balance_cached(account.external_account_id)

    async def get_portfolio_summary(self, account: NormalizedAccount) -> PortfolioSummary | None:
        self._require_auth()
        row = await self._portfolio_row(account.external_account_id)
        cash = await self._balance_cached(account.external_account_id)
        return parser.summary_from_portfolio_row(row, cash=cash)

    async def get_transactions(self, account: NormalizedAccount) -> list[NormalizedTransaction]:
        return []

    async def _portfolios_cached(self) -> list[dict[str, Any]]:
        if self._portfolios is not None:
            return self._portfolios
        body = await self._api("GET", api_paths.PORTFOLIO)
        data = body.get("data") if isinstance(body, dict) else None
        self._portfolios = [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
        return self._portfolios

    async def _portfolio_row(self, portfolio_id: str) -> dict[str, Any] | None:
        for row in await self._portfolios_cached():
            if str(row.get("portfolio_id")) == str(portfolio_id):
                return row
        return None

    async def _balance_cached(self, portfolio_id: str) -> Decimal | None:
        if portfolio_id in self._balances:
            return self._balances[portfolio_id]
        try:
            body = await self._api("GET", api_paths.balance(portfolio_id))
        except AppError as exc:
            if exc.status_code in {404, 422, 502, 503}:
                logger.warning("meritrade balance unavailable for %s: %s", portfolio_id, exc.message)
                self._balances[portfolio_id] = None
                return None
            raise
        data = body.get("data") if isinstance(body, dict) else None
        cash = parser.to_decimal(data.get("balance")) if isinstance(data, dict) else None
        self._balances[portfolio_id] = cash
        return cash

    # --------------------------------------------------------------- deposits

    async def get_deposit_instructions(self) -> DepositInstructions:
        self._require_auth()
        rows = await self._portfolios_cached()
        if not rows:
            raise AppError(ErrorCode.VALIDATION_ERROR, "No Meritrade portfolio available for funding", status_code=422)
        pid = rows[0].get("portfolio_id")
        body = await self._api("GET", api_paths.wallet_account(pid), allow_error=True)
        if not isinstance(body, dict) or not body.get("status"):
            msg = body.get("message") if isinstance(body, dict) else None
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                str(msg or "Meritrade funding account is not available yet"),
                status_code=422,
                details={"broker": body if isinstance(body, dict) else {}},
            )
        try:
            return parser.deposit_from_wallet(body)
        except ValueError as exc:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"Meritrade funding details incomplete: {exc}",
                status_code=422,
                details={"broker": body if isinstance(body, dict) else {}},
            ) from exc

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
        return parser.instruments_from_securities(rows, search=search, page=page, per_page=per_page)

    async def _all_securities(self) -> list[dict[str, Any]]:
        if self._securities is not None:
            return self._securities
        body = await self._api("GET", api_paths.SECURITIES)
        data = body.get("data") if isinstance(body, dict) else None
        self._securities = [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
        return self._securities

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

        rows = await self._portfolios_cached()
        if not rows:
            raise AppError(ErrorCode.VALIDATION_ERROR, "No Meritrade portfolio available for trading", status_code=422)
        # Prefer account from request; else first portfolio.
        pid = str(order.account_external_id) if order.account_external_id else str(rows[0].get("portfolio_id"))

        term = await self._default_order_term()
        payload: dict[str, Any] = {
            "quantity": int(order.quantity),
            "order_type": order.side.value.upper(),
            "order_term": term,
            "price_type": "LIMIT" if is_limit else "MARKET",
            # SPA sets cash_account_id = portfolio_id
            "cash_account_id": str(pid),
            "security": symbol,
        }
        if is_limit and order.limit_price is not None:
            payload["limit_price"] = float(order.limit_price)

        await self._api("POST", api_paths.ORDER_VALIDATE, json_body=payload)
        body = await self._api("POST", api_paths.ORDER_SUBMIT, json_body=payload, allow_error=True)
        if not isinstance(body, dict) or not body.get("status"):
            msg = body.get("message") if isinstance(body, dict) else None
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                str(msg or "Meritrade rejected the order"),
                status_code=422,
                details={"broker": body if isinstance(body, dict) else {}},
            )
        data = body.get("data") if isinstance(body.get("data"), dict) else body.get("data")
        order_id = None
        message = "Order submitted via Meritrade"
        if isinstance(data, dict):
            order_id = str(data.get("reference") or data.get("id") or data.get("order_id") or "") or None
            message = str(data.get("message") or message)
        elif isinstance(data, str):
            message = data
        return OrderResult(
            external_order_id=order_id,
            status="submitted",
            symbol=symbol,
            side=order.side,
            message=message,
            raw=body if isinstance(body, dict) else {"resp": body},
        )

    async def _default_order_term(self) -> str:
        if self._order_terms is None:
            body = await self._api("GET", api_paths.ORDER_TERMS)
            data = body.get("data") if isinstance(body, dict) else None
            self._order_terms = [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
        for row in self._order_terms:
            if row.get("is_default"):
                return str(row.get("code") or "DAY")
        if self._order_terms:
            return str(self._order_terms[0].get("code") or "DAY")
        return "DAY"

    # -------------------------------------------------------------- lifecycle

    async def test_connection(self) -> AuthResult:
        try:
            await self._ensure_client()
            assert self._client is not None
            resp = await self._client.get(api_paths.APP_ORIGIN + "/", headers={"User-Agent": _USER_AGENT})
            ok = resp.status_code < 500
            return AuthResult(
                success=ok,
                status="authenticated" if ok else "failed",
                message="Meritrade portal reachable" if ok else f"HTTP {resp.status_code}",
            )
        except Exception:
            logger.exception("meritrade test_connection failed")
            return AuthResult(success=False, status="failed", message="Unable to reach Meritrade")
        finally:
            await self.disconnect()

    async def disconnect(self) -> None:
        self._authenticated = False
        self._portfolios = None
        self._balances = {}
        self._securities = None
        self._order_terms = None
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                logger.exception("Error closing meritrade HTTP client (ignored)")
            finally:
                self._client = None

    # ----------------------------------------------------------------- http

    def _require_auth(self) -> None:
        if not self._authenticated or not self._token:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Not authenticated with Meritrade", status_code=401)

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
            "channel": "web",
            "X-Registration-Key": api_paths.REGISTRATION_KEY,
        }
        if auth and self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def _ensure_fresh_token(self) -> None:
        if not self._token:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Missing Meritrade session token", status_code=401)
        if self._expires_at and datetime.now(timezone.utc) < self._expires_at:
            return
        # Prefer password re-login because live refresh endpoint returned 404.
        if self._password_creds:
            await self._password_relogin()
            return
        await self._refresh()

    async def _password_relogin(self) -> None:
        assert self._password_creds is not None
        assert self._client is not None
        resp = await self._client.post(
            api_paths.LOGIN,
            json={"email": self._password_creds["username"], "password": self._password_creds["password"]},
            headers=self._json_headers(auth=False),
        )
        body = resp.json() if resp.content else {}
        if resp.status_code >= 400 or not isinstance(body, dict) or not body.get("status"):
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Meritrade re-login failed", status_code=401)
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        token = data.get("token")
        if not token:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Meritrade re-login missing token", status_code=401)
        self._apply_tokens(str(token), data.get("refresh_token"), data.get("expires_in"))
        user = data.get("user") if isinstance(data.get("user"), dict) else {}
        if user:
            self._user = user

    async def _refresh(self) -> None:
        assert self._client is not None
        if not self._refresh_token:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Missing Meritrade refresh token", status_code=401)
        headers = self._json_headers(auth=False)
        headers["Authorization"] = f"Bearer {self._refresh_token}"
        resp = await self._client.post(api_paths.REFRESH, content=b"", headers=headers)
        body = resp.json() if resp.content else {}
        if resp.status_code >= 400 or not isinstance(body, dict) or not body.get("status"):
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Meritrade session refresh failed", status_code=401)
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        token = data.get("token")
        if not token:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Meritrade refresh missing access token", status_code=401)
        self._apply_tokens(str(token), data.get("refresh_token") or self._refresh_token, data.get("expires_in"))

    async def _api(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        allow_error: bool = False,
    ) -> Any:
        await self._ensure_client()
        await self._ensure_fresh_token()
        assert self._client is not None
        url = path if path.startswith("http") else path
        if url.startswith("http") and not _host_allowed(url):
            raise AppError(ErrorCode.PROVIDER_UNAVAILABLE, "URL not on Meritrade allow-list", status_code=502)

        async def _once() -> httpx.Response:
            assert self._client is not None
            return await self._client.request(
                method,
                url,
                json=json_body,
                params=params,
                headers=self._json_headers(auth=True),
            )

        resp = await _once()
        if resp.status_code in {401, 403}:
            try:
                if self._password_creds:
                    await self._password_relogin()
                else:
                    await self._refresh()
                resp = await _once()
            except AppError:
                pass
        try:
            body = resp.json() if resp.content else {}
        except Exception:
            body = {"raw": (resp.text or "")[:1000]}

        if allow_error:
            return body
        if resp.status_code >= 500:
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"Meritrade returned HTTP {resp.status_code}",
                status_code=502,
                details={"broker": body if isinstance(body, dict) else {}},
            )
        if resp.status_code >= 400 or (isinstance(body, dict) and body.get("status") is False):
            msg = body.get("message") if isinstance(body, dict) else None
            raise AppError(
                ErrorCode.VALIDATION_ERROR if resp.status_code < 500 else ErrorCode.PROVIDER_UNAVAILABLE,
                str(msg or f"Meritrade request failed (HTTP {resp.status_code})"),
                status_code=422 if resp.status_code < 500 else 502,
                details={"broker": body if isinstance(body, dict) else {}},
            )
        return body
