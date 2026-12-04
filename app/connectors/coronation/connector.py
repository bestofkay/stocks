"""Coronation Wealth Hub authenticated-HTTP connector.

Implementation status: OPERATIONAL (live-verified 2026-11-16)
-------------------------------------------------------------
Cookie ``access_token`` login, AES-GCM response decrypt, portfolio sync,
NGX instruments, fee preview, and equity ``place-trade`` observed live.
VNUBAN funding details depend on brokerage wallet setup; discovery account
returned ``VNUBAN retrieval failed`` / empty holdings (valid empty state).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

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

WAT = timezone(timedelta(hours=1))
SESSION_KEY = "api_session"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
_AES_KEY = base64.b64decode(api_paths.AES_GCM_KEY_B64)


def _host_allowed(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return bool(host) and host in api_paths.APPROVED_DOMAINS


def decrypt_payload(payload_b64: str) -> Any:
    raw = base64.b64decode(payload_b64)
    iv, ct = raw[:12], raw[12:]
    pt = AESGCM(_AES_KEY).decrypt(iv, ct, None)
    return json.loads(pt.decode("utf-8"))


def maybe_decrypt(obj: Any) -> Any:
    if isinstance(obj, dict) and obj.get("encrypted") is True and isinstance(obj.get("payload"), str):
        return decrypt_payload(obj["payload"])
    if isinstance(obj, dict):
        out = dict(obj)
        for key in ("data", "error"):
            val = out.get(key)
            if isinstance(val, dict) and val.get("encrypted") is True and isinstance(val.get("payload"), str):
                out[key] = decrypt_payload(val["payload"])
        return out
    return obj


@register_connector("coronation")
class CoronationConnector(BrokerConnector):
    provider_id = "coronation"
    provider_name = "Coronation Wealth"

    transport: httpx.AsyncBaseTransport | None = None

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._expires_at: datetime | None = None
        self._authenticated = False
        self._profile: dict[str, Any] = {}
        self._portfolio_full: dict[str, Any] | None = None
        self._equities_balance: dict[str, Any] | None = None
        self._instruments_cache: list[dict[str, Any]] | None = None

    @classmethod
    def metadata(cls) -> ProviderMetadata:
        return ProviderMetadata(
            provider_id="coronation",
            provider_name="Coronation Wealth",
            connector_type=ConnectorType.AUTHENTICATED_HTTP,
            implementation_status=ImplementationStatus.OPERATIONAL,
            auth_methods=[AuthMethod.USERNAME_PASSWORD],
            required_credential_fields=[
                CredentialField(
                    name="username",
                    label="Email",
                    field_type="email",
                    required=True,
                    secret=False,
                    description="Email used on wealth.coronation.ng",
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
                "Authenticated HTTP against wealth.coronation.ng (cookie access_token + AES-GCM). "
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
        session = (options.get(SESSION_KEY) if isinstance(options.get(SESSION_KEY), dict) else None) or {}
        if session.get("access_token") and session.get("refresh_token"):
            self._access_token = str(session["access_token"])
            self._refresh_token = str(session["refresh_token"])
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
                return self._auth_success("Authenticated via stored Coronation session", "session")
            except Exception:
                logger.info("coronation stored session invalid; falling back to password login")

        username = (credentials.get("username") or credentials.get("email") or "").strip()
        password = credentials.get("password") or ""
        if not username or not password:
            return AuthResult(success=False, status="failed", message="Email and password are required")

        try:
            await self._ensure_client()
            assert self._client is not None
            resp = await self._client.post(
                api_paths.SIGN_IN,
                json={"email": username, "password": password},
                headers=self._json_headers(auth=False),
            )
            body = maybe_decrypt(resp.json() if resp.content else {})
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
            data = body.get("data") if isinstance(body.get("data"), dict) else {}
            token = data.get("token")
            refresh = data.get("refresh_token")
            if not token or not refresh:
                return AuthResult(success=False, status="failed", message="Login response missing tokens")
            if data.get("is_bvn_verified") is False:
                return AuthResult(
                    success=False,
                    status="failed",
                    message=str(data.get("message") or "BVN verification required on Coronation Wealth"),
                )
            self._apply_tokens(str(token), str(refresh), data.get("expires_in"))
            await self._load_profile()
            self._authenticated = True
            return self._auth_success("Authenticated successfully", "password")
        except httpx.TimeoutException as exc:
            raise AppError(ErrorCode.AUTHENTICATION_TIMEOUT, "Coronation authentication timed out", status_code=503) from exc
        except AppError:
            raise
        except Exception as exc:
            logger.exception("coronation authenticate failed")
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "Authentication attempt failed due to a provider or network error",
                status_code=503,
            ) from exc

    def _apply_tokens(self, access: str, refresh: str, expires_in: Any) -> None:
        self._access_token = access
        self._refresh_token = refresh
        try:
            seconds = int(expires_in) if expires_in is not None else 300
        except (TypeError, ValueError):
            seconds = 300
        # refresh a bit early
        self._expires_at = datetime.now(timezone.utc) + timedelta(seconds=max(30, seconds - 30))

    def _auth_success(self, message: str, mode: str) -> AuthResult:
        return AuthResult(
            success=True,
            status="authenticated",
            message=message,
            session_metadata={
                "auth_mode": mode,
                "user_id": (self._profile.get("user") or {}).get("id"),
                "mongo_id": self._profile.get("mongo_id"),
            },
            options_patch={SESSION_KEY: self._session_blob()},
        )

    def _session_blob(self) -> dict[str, Any]:
        return {
            "access_token": self._access_token,
            "refresh_token": self._refresh_token,
            "expires_at": self._expires_at.isoformat() if self._expires_at else None,
            "profile": self._profile,
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }

    async def _load_profile(self) -> None:
        body = await self._api("GET", api_paths.PROFILE)
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Coronation profile unavailable", status_code=401)
        self._profile = data

    # -------------------------------------------------------------- portfolio

    async def get_accounts(self) -> list[NormalizedAccount]:
        self._require_auth()
        bal = await self._equities_balance_cached()
        return parser.accounts_from_profile(self._profile, equities_balance=bal)

    async def get_holdings(self, account: NormalizedAccount) -> list[NormalizedHolding]:
        self._require_auth()
        full = await self._portfolio_full_cached()
        kind = account.external_account_id.split(":", 1)[0]
        return parser.holdings_from_portfolio_full(full, account_kind=kind)

    async def get_cash_balance(self, account: NormalizedAccount) -> Decimal | None:
        self._require_auth()
        if account.external_account_id.startswith(parser.FUNDS_ACCOUNT_ID):
            return None
        bal = await self._equities_balance_cached()
        return parser.cash_from_equities_balance(bal)

    async def get_portfolio_summary(self, account: NormalizedAccount) -> PortfolioSummary | None:
        self._require_auth()
        full = await self._portfolio_full_cached()
        kind = account.external_account_id.split(":", 1)[0]
        cash = await self.get_cash_balance(account)
        return parser.summary_from_portfolio(full, cash=cash, account_kind=kind)

    async def get_transactions(self, account: NormalizedAccount) -> list[NormalizedTransaction]:
        return []

    async def _portfolio_full_cached(self) -> dict[str, Any]:
        if self._portfolio_full is not None:
            return self._portfolio_full
        try:
            body = await self._api("GET", api_paths.PORTFOLIO_FULL)
        except AppError as exc:
            # Broker intermittently 500s; empty portfolio is preferable to failing sync.
            if exc.status_code in {502, 503, 504}:
                logger.warning("coronation portfolio/full unavailable: %s", exc.message)
                self._portfolio_full = {"Data": {"userStocks": [], "userFunds": []}, "balance": {}}
                return self._portfolio_full
            raise
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise AppError(ErrorCode.PORTFOLIO_EXTRACTION_FAILED, "Coronation portfolio response unexpected", status_code=502)
        self._portfolio_full = data
        return data

    async def _equities_balance_cached(self) -> dict[str, Any]:
        if self._equities_balance is not None:
            return self._equities_balance
        try:
            body = await self._api("GET", api_paths.EQUITIES_BALANCE)
        except AppError as exc:
            if exc.status_code in {502, 503, 504}:
                logger.warning("coronation equities/balance unavailable: %s", exc.message)
                self._equities_balance = {}
                return self._equities_balance
            raise
        data = body.get("data") if isinstance(body, dict) else None
        self._equities_balance = data if isinstance(data, dict) else {}
        return self._equities_balance

    # --------------------------------------------------------------- deposits

    async def get_deposit_instructions(self) -> DepositInstructions:
        self._require_auth()
        body = await self._api("GET", api_paths.EQUITIES_BANK_DETAILS, allow_error=True)
        if not isinstance(body, dict) or not body.get("success"):
            msg = None
            err = body.get("error") if isinstance(body, dict) else None
            if isinstance(err, dict):
                msg = err.get("message") or err.get("Message")
            if not msg and isinstance(body, dict):
                msg = body.get("message")
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                str(msg or "Coronation brokerage funding account is not available yet"),
                status_code=422,
                details={"broker": body if isinstance(body, dict) else {}},
            )
        data = body.get("data") if isinstance(body.get("data"), dict) else body
        user = self._profile.get("user") if isinstance(self._profile.get("user"), dict) else {}
        try:
            return parser.deposit_from_bank_details(data, account_name=str(user.get("name") or "") or None)
        except ValueError as exc:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"Coronation funding details incomplete: {exc}",
                status_code=422,
                details={"broker": data if isinstance(data, dict) else {}},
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
        rows = await self._all_instruments()
        return parser.instruments_from_explore(rows, search=search, page=page, per_page=per_page)

    async def _all_instruments(self) -> list[dict[str, Any]]:
        if self._instruments_cache is not None:
            return self._instruments_cache
        body = await self._api("GET", api_paths.EQUITIES_EXPLORE)
        data = body.get("data") if isinstance(body, dict) else None
        rows = data.get("Data") if isinstance(data, dict) else None
        self._instruments_cache = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
        return self._instruments_cache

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

        today = datetime.now(WAT).date().isoformat()
        side = api_paths.TRADE_BUY if order.side.value.lower() == "buy" else api_paths.TRADE_SELL
        payload = {
            "stockCode": symbol,
            "sTradeAction": side,
            "sUnits": int(order.quantity),
            "sOrderType": api_paths.ORDER_LIMIT if is_limit else api_paths.ORDER_MARKET,
            "sPriceLimit": float(order.limit_price) if is_limit and order.limit_price is not None else 0,
            "sTimeInForce": api_paths.TIF_DAY,
            "sEffectiveDate": today,
            "sDateLimit": today,
            "smspin": 1000,
            "instructions": "Execute immediately",
        }
        body = await self._api("POST", api_paths.EQUITIES_PLACE_TRADE, json_body=payload, allow_error=True)
        if not isinstance(body, dict) or not body.get("success"):
            msg = None
            if isinstance(body, dict):
                err = body.get("error")
                if isinstance(err, dict):
                    msg = err.get("message") or err.get("Message")
                msg = msg or body.get("message")
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                str(msg or "Coronation rejected the order"),
                status_code=422,
                details={"broker": body if isinstance(body, dict) else {}},
            )
        data = body.get("data") if isinstance(body.get("data"), dict) else body.get("data")
        order_id = None
        message = "Order submitted via Coronation Wealth"
        if isinstance(data, dict):
            order_id = str(data.get("reference") or data.get("id") or data.get("orderId") or "") or None
            message = str(data.get("message") or data.get("Message") or message)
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

    # -------------------------------------------------------------- lifecycle

    async def test_connection(self) -> AuthResult:
        try:
            await self._ensure_client()
            assert self._client is not None
            resp = await self._client.get(api_paths.BASE + "/", headers={"User-Agent": _USER_AGENT})
            ok = resp.status_code < 500
            return AuthResult(
                success=ok,
                status="authenticated" if ok else "failed",
                message="Coronation Wealth portal reachable" if ok else f"HTTP {resp.status_code}",
            )
        except Exception:
            logger.exception("coronation test_connection failed")
            return AuthResult(success=False, status="failed", message="Unable to reach Coronation Wealth")
        finally:
            await self.disconnect()

    async def disconnect(self) -> None:
        self._authenticated = False
        self._portfolio_full = None
        self._equities_balance = None
        self._instruments_cache = None
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                logger.exception("Error closing coronation HTTP client (ignored)")
            finally:
                self._client = None

    # ----------------------------------------------------------------- http

    def _require_auth(self) -> None:
        if not self._authenticated or not self._access_token:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Not authenticated with Coronation Wealth", status_code=401)

    async def _ensure_client(self) -> None:
        if self._client is not None:
            return
        kwargs: dict[str, Any] = {
            "base_url": api_paths.BASE,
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
            "Origin": api_paths.BASE,
            "Referer": f"{api_paths.BASE}/",
            "User-Agent": _USER_AGENT,
        }
        if auth and self._access_token:
            headers["Cookie"] = f"access_token={self._access_token}"
            if self._refresh_token:
                headers["Cookie"] += f"; refresh_token={self._refresh_token}"
        return headers

    async def _ensure_fresh_token(self) -> None:
        if not self._access_token or not self._refresh_token:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Missing Coronation session tokens", status_code=401)
        if self._expires_at and datetime.now(timezone.utc) < self._expires_at:
            return
        await self._refresh()

    async def _refresh(self) -> None:
        assert self._client is not None
        assert self._refresh_token
        resp = await self._client.post(
            api_paths.REFRESH,
            json={"token": self._refresh_token},
            headers=self._json_headers(auth=True),
        )
        body = maybe_decrypt(resp.json() if resp.content else {})
        if resp.status_code >= 400 or not isinstance(body, dict) or not body.get("success"):
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Coronation session refresh failed", status_code=401)
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        token = data.get("token")
        refresh = data.get("refresh_token") or self._refresh_token
        if not token:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Coronation refresh missing access token", status_code=401)
        self._apply_tokens(str(token), str(refresh), data.get("expires_in"))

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
            raise AppError(ErrorCode.PROVIDER_UNAVAILABLE, "URL not on Coronation allow-list", status_code=502)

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
            # try one refresh
            try:
                await self._refresh()
                resp = await _once()
            except AppError:
                pass
        # Wealth Hub intermittently returns 500/503 (nginx / PHP memory); brief retries.
        if not allow_error and resp.status_code in {500, 502, 503}:
            for attempt in range(3):
                await asyncio.sleep(1.5 + attempt)
                resp = await _once()
                if resp.status_code not in {500, 502, 503}:
                    break
        try:
            body = maybe_decrypt(resp.json() if resp.content else {})
        except Exception:
            body = {"raw": (resp.text or "")[:1000]}

        if allow_error:
            return body
        if resp.status_code >= 500:
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"Coronation returned HTTP {resp.status_code}",
                status_code=502,
                details={"broker": body if isinstance(body, dict) else {}},
            )
        if resp.status_code >= 400 or (isinstance(body, dict) and body.get("success") is False):
            msg = None
            if isinstance(body, dict):
                err = body.get("error")
                if isinstance(err, dict):
                    msg = err.get("message") or err.get("Message")
                msg = msg or body.get("message")
            raise AppError(
                ErrorCode.VALIDATION_ERROR if resp.status_code < 500 else ErrorCode.PROVIDER_UNAVAILABLE,
                str(msg or f"Coronation request failed (HTTP {resp.status_code})"),
                status_code=422 if resp.status_code < 500 else 502,
                details={"broker": body if isinstance(body, dict) else {}},
            )
        return body
