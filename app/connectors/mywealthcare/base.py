"""Shared MyWealthCare connector base — NextAuth credentials + tRPC.

Subclass with ClassVars (provider_id, origin, tenant_id, approved_domains, …)
and register with ``@register_connector``. Used by PAC Securities and other
``*.portal.prod.mywealthcare.io`` tenants.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, ClassVar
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
    OrderSide,
    OrderType,
    PortfolioSummary,
    ProviderMetadata,
)
from app.core.errors import AppError, ErrorCode

from . import api_paths, parser

logger = logging.getLogger(__name__)

SESSION_KEY = "api_session"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)


class MyWealthCareConnector(BrokerConnector):
    """Subclass and set the ClassVars; register with @register_connector."""

    provider_id: ClassVar[str] = ""
    provider_name: ClassVar[str] = ""
    origin: ClassVar[str] = ""
    tenant_id: ClassVar[str] = ""
    approved_domains: ClassVar[frozenset[str]] = frozenset()
    username_label: ClassVar[str] = "Username"
    extra_blockers: ClassVar[list[str]] = []
    implementation_status: ClassVar[ImplementationStatus] = ImplementationStatus.SCAFFOLDED

    transport: httpx.AsyncBaseTransport | None = None

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._authenticated = False
        self._user: dict[str, Any] = {}
        self._accounts_raw: list[dict[str, Any]] | None = None
        self._valuation: dict[str, Any] | None = None
        self._equities: dict[str, dict[str, Any]] = {}

    @classmethod
    def metadata(cls) -> ProviderMetadata:
        return ProviderMetadata(
            provider_id=cls.provider_id,
            provider_name=cls.provider_name,
            connector_type=ConnectorType.AUTHENTICATED_HTTP,
            implementation_status=cls.implementation_status,
            auth_methods=[AuthMethod.USERNAME_PASSWORD],
            required_credential_fields=[
                CredentialField(
                    name="username",
                    label=cls.username_label,
                    field_type="string",
                    required=True,
                    secret=False,
                    description=f"{cls.provider_name} portal username",
                ),
                CredentialField(
                    name="password",
                    label="Password",
                    field_type="password",
                    required=True,
                    secret=True,
                ),
            ],
            optional_credential_fields=[
                CredentialField(
                    name="otp",
                    label="OTP / 2FA code",
                    field_type="otp",
                    required=False,
                    secret=True,
                    description="Provide when the portal requires two-factor authentication",
                ),
            ],
            mfa_supported=True,
            capabilities=[
                DataCapability.ACCOUNTS,
                DataCapability.HOLDINGS,
                DataCapability.CASH_BALANCE,
                DataCapability.TRANSACTIONS,
                DataCapability.PORTFOLIO_SUMMARY,
                DataCapability.DEPOSIT_INSTRUCTIONS,
                DataCapability.ORDERS,
                DataCapability.INSTRUMENTS,
                DataCapability.MFA,
            ],
            approved_domains=sorted(cls.approved_domains),
            notes=(
                f"MyWealthCare portal at {cls.origin} (tenant={cls.tenant_id}; NextAuth cookie + tRPC). "
                "Caveats: " + "; ".join(api_paths.COMMON_BLOCKERS + list(cls.extra_blockers))
            ),
            operational=cls.implementation_status == ImplementationStatus.OPERATIONAL,
        )

    # ------------------------------------------------------------------ auth

    async def authenticate(self, credentials: dict[str, Any], options: dict[str, Any] | None = None) -> AuthResult:
        options = options or {}
        username = (credentials.get("username") or "").strip()
        password = credentials.get("password") or ""
        otp = (credentials.get("otp") or "").strip()
        try:
            session = options.get(SESSION_KEY)
            if isinstance(session, dict) and session.get("cookies") and not otp:
                if await self._resume(session["cookies"]):
                    return self._auth_success("Authenticated via stored portal session", "session")
                await self._reset_client()

            if not username or not password:
                return AuthResult(success=False, status="failed", message="Username and password are required")

            client = await self._ensure_client()
            await client.get(api_paths.TENANT_HOST)
            csrf_resp = await client.get(api_paths.CSRF)
            csrf = ""
            try:
                csrf = csrf_resp.json().get("csrfToken") or ""
            except Exception:
                csrf = ""
            if not csrf:
                raise AppError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    f"{self.provider_name} CSRF token missing",
                    status_code=502,
                )

            resp = await client.post(
                api_paths.CREDENTIALS,
                data={
                    "csrfToken": csrf,
                    "username": username,
                    "password": password,
                    "twoFactorToken": otp,
                    "callbackUrl": f"{self.origin}/dashboard",
                    "json": "true",
                    "redirect": "false",
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            try:
                body = resp.json()
            except Exception:
                body = {}
            if not isinstance(body, dict):
                body = {}

            if resp.status_code >= 400:
                # Don't echo the raw body (may contain session data); keep only a short error string.
                reason = body.get("error") or body.get("message")
                reason = str(reason)[:200] if isinstance(reason, str) and reason else ""
                return AuthResult(
                    success=False,
                    status="failed",
                    message=f"Login rejected (HTTP {resp.status_code})" + (f": {reason}" if reason else ""),
                )

            url = str(body.get("url") or "")
            if "two-factor" in url.lower() or "2fa" in url.lower():
                return AuthResult(
                    success=False,
                    status="mfa_required",
                    message="Two-factor authentication required. Submit the code via /connections/{id}/mfa and re-sync.",
                    mfa_challenge={"type": "otp", "provider": self.provider_id},
                )

            session_resp = await client.get(api_paths.SESSION)
            session_json = session_resp.json() if session_resp.status_code == 200 else {}
            user = session_json.get("user") if isinstance(session_json, dict) else None
            if not isinstance(user, dict) or not user.get("clientId"):
                return AuthResult(
                    success=False,
                    status="failed",
                    message="Authentication failed. Check credentials.",
                )
            self._user = user
            self._authenticated = True
            return self._auth_success("Authenticated successfully", "password")
        except AppError:
            raise
        except httpx.TimeoutException as exc:
            await self.disconnect()
            raise AppError(
                ErrorCode.AUTHENTICATION_TIMEOUT,
                f"{self.provider_name} login timed out",
                status_code=503,
            ) from exc
        except Exception as exc:
            logger.exception("%s authenticate failed", self.provider_id)
            await self.disconnect()
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "Authentication attempt failed due to a provider or network error",
                status_code=503,
            ) from exc

    async def submit_mfa(self, code: str, challenge: dict[str, Any] | None = None) -> AuthResult:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "Re-authenticate with username, password, and otp together",
            status_code=422,
        )

    async def _resume(self, cookies: dict[str, str]) -> bool:
        client = await self._ensure_client()
        host = urlparse(self.origin).hostname or ""
        for k, v in cookies.items():
            client.cookies.set(k, v, domain=host)
        try:
            resp = await client.get(api_paths.SESSION)
            data = resp.json()
            user = data.get("user") if isinstance(data, dict) else None
            if isinstance(user, dict) and user.get("clientId"):
                self._user = user
                self._authenticated = True
                return True
        except Exception:
            return False
        return False

    def _auth_success(self, message: str, mode: str) -> AuthResult:
        self._authenticated = True
        cookies = {c.name: c.value for c in self._client.cookies.jar} if self._client else {}
        return AuthResult(
            success=True,
            status="authenticated",
            message=message,
            session_metadata={"auth_mode": mode, "client_id": self._user.get("clientId")},
            options_patch={
                SESSION_KEY: {
                    "cookies": cookies,
                    "saved_at": datetime.now(timezone.utc).isoformat(),
                    "user": {
                        "clientId": self._user.get("clientId"),
                        "clientCode": self._user.get("clientCode"),
                        "username": self._user.get("username"),
                    },
                }
            }
            if cookies
            else None,
        )

    # -------------------------------------------------------------- portfolio

    async def get_accounts(self) -> list[NormalizedAccount]:
        self._require_auth()
        rows = await self._load_accounts()
        return parser.accounts_from_list(rows, provider_name=self.provider_name)

    async def get_holdings(self, account: NormalizedAccount) -> list[NormalizedHolding]:
        self._require_auth()
        report = await self._load_valuation()
        return parser.holdings_from_valuation(report, account_id=account.external_account_id)

    async def get_cash_balance(self, account: NormalizedAccount) -> Decimal | None:
        self._require_auth()
        rows = await self._load_accounts()
        for row in rows:
            if str(row.get("id")) == account.external_account_id:
                return parser._dec(row.get("cashBalance"))
        report = await self._load_valuation()
        return parser._dec(report.get("totalCashBalance"))

    async def get_portfolio_summary(self, account: NormalizedAccount) -> PortfolioSummary | None:
        self._require_auth()
        cash = await self.get_cash_balance(account)
        report = await self._load_valuation()
        return parser.summary_from_valuation(report, cash=cash)

    async def get_transactions(self, account: NormalizedAccount) -> list[NormalizedTransaction]:
        self._require_auth()
        page = await self._trpc_query(
            api_paths.CASH_TXNS,
            {"accountId": account.external_account_id, "page": 0, "size": 100},
        )
        if not isinstance(page, dict):
            return []
        return parser.cash_txns_from_page(page)

    async def get_deposit_instructions(self) -> DepositInstructions:
        self._require_auth()
        rows = await self._load_accounts()
        if not rows:
            raise AppError(ErrorCode.PROVIDER_UNAVAILABLE, "No investment accounts found", status_code=502)
        row = rows[0]
        dep = parser.deposit_from_account(row, client_code=str(self._user.get("clientCode") or "") or None)
        if dep is not None:
            return dep
        return parser.deposit_fallback(
            provider_name=self.provider_name,
            trading_account_no=row.get("tradingAccountNo"),
            client_code=str(self._user.get("clientCode") or "") or None,
            account_name=row.get("accountLabel") or self._user.get("clientLabel"),
        )

    # ---------------------------------------------------------- instruments

    async def list_markets(self) -> list[MarketInfo]:
        self._require_auth()
        payload = await self._trpc_query(api_paths.MARKET_LIST, None)
        return parser.markets_from_list(payload if isinstance(payload, (dict, list)) else {})

    async def list_instruments(
        self,
        *,
        market_id: str | None = None,
        search: str | None = None,
        page: int = 1,
        per_page: int = 100,
    ) -> InstrumentListResult:
        self._require_auth()
        market = (market_id or "NGX").strip().upper()
        raw = await self._trpc_query(api_paths.LIST_EQUITY, market)
        if not isinstance(raw, dict):
            return InstrumentListResult(market_id=market, page=page, per_page=per_page, total=0, instruments=[])
        # cache symbols for order placement
        for row in raw.get("content") or []:
            sym = str(row.get("secId") or "").upper()
            if sym:
                self._equities[sym] = row
        return parser.instruments_from_equity_page(
            raw, market_id=market, search=search, page_no=page, per_page=per_page
        )

    # ----------------------------------------------------------------- orders

    async def place_order(self, order: OrderRequest) -> OrderResult:
        self._require_auth()
        symbol = (order.symbol or "").strip().upper()
        if not symbol:
            raise AppError(ErrorCode.VALIDATION_ERROR, "symbol is required", status_code=422)
        if order.quantity is None or order.quantity <= 0:
            raise AppError(ErrorCode.VALIDATION_ERROR, "quantity must be positive", status_code=422)
        if order.order_type == OrderType.LIMIT and (order.limit_price is None or order.limit_price <= 0):
            raise AppError(ErrorCode.VALIDATION_ERROR, "limit_price is required for limit orders", status_code=422)

        rows = await self._load_accounts()
        acct = None
        if order.account_external_id:
            acct = next((r for r in rows if str(r.get("id")) == order.account_external_id), None)
        if acct is None and rows:
            acct = rows[0]
        if acct is None:
            raise AppError(ErrorCode.PROVIDER_UNAVAILABLE, "No investment account available for trading", status_code=502)

        side = "BUY" if order.side == OrderSide.BUY else "SELL"
        order_type = "LIMIT" if order.order_type == OrderType.LIMIT else "MARKET"
        expires = (date.today() + timedelta(days=1)).isoformat()
        body: dict[str, Any] = {
            "side": side,
            "tif": "DAY",
            "marketCode": "NGX",
            "secId": symbol,
            "requestedQty": float(order.quantity),
            "orderType": order_type,
            "numberOfLegs": 1,
            "assetType": "EQUITY",
            "expires": expires,
            "autoApprove": False,
            "allOrNone": False,
            "accountId": acct["id"],
            "tradingAccountNo": acct.get("tradingAccountNo"),
            "currency": acct.get("currency") or "NGN",
            "notes": "",
        }
        if order_type == "LIMIT":
            body["limitPrice"] = float(order.limit_price)

        validated = await self._trpc_mutation(api_paths.VALIDATE_ORDER, body)
        if not isinstance(validated, dict) or validated.get("error"):
            msg = _error_message(validated) or "Order validation failed"
            raise AppError(ErrorCode.VALIDATION_ERROR, msg, status_code=422)

        submit = {k: v for k, v in validated.items() if v is not None}
        # Market orders must omit limit/stop prices (portal rejects nulls on addOrder).
        if order_type == "MARKET":
            submit.pop("limitPrice", None)
            submit.pop("stopPrice", None)
        submit["idempotencyId"] = str(uuid.uuid4())
        placed = await self._trpc_mutation(api_paths.ADD_ORDER, submit)
        if not isinstance(placed, dict) or placed.get("error"):
            msg = _error_message(placed) or "Order placement failed"
            raise AppError(ErrorCode.PROVIDER_UNAVAILABLE, msg, status_code=502)
        return parser.order_result_from_payload(placed, side=side, symbol=symbol)

    # --------------------------------------------------------------- helpers

    async def _load_accounts(self) -> list[dict[str, Any]]:
        if self._accounts_raw is None:
            client_id = self._client_id()
            data = await self._trpc_query(api_paths.INVEST_ACCOUNTS, client_id)
            self._accounts_raw = data if isinstance(data, list) else []
        return self._accounts_raw

    async def _load_valuation(self) -> dict[str, Any]:
        if self._valuation is None:
            client_id = self._client_id()
            currency = self._user.get("valuationCurrency") or "NGN"
            data = await self._trpc_query(
                api_paths.VALUATION,
                {"clientId": client_id, "currency": currency},
            )
            self._valuation = data if isinstance(data, dict) else {}
        return self._valuation

    def _client_id(self) -> str:
        cid = str(self._user.get("clientId") or "")
        if not cid:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Not authenticated", status_code=401)
        return cid

    def _require_auth(self) -> None:
        if not self._authenticated:
            raise AppError(
                ErrorCode.INVALID_CREDENTIALS,
                f"Not authenticated with {self.provider_name}",
                status_code=401,
            )

    async def _trpc_query(self, path: str, payload: Any) -> Any:
        client = await self._ensure_client()
        enc = json.dumps({"0": {"json": payload}})
        resp = await client.get(f"{api_paths.TRPC}/{path}", params={"batch": "1", "input": enc})
        return _unwrap_trpc(resp)

    async def _trpc_mutation(self, path: str, payload: Any) -> Any:
        client = await self._ensure_client()
        body = json.dumps({"0": {"json": payload}})
        resp = await client.post(
            f"{api_paths.TRPC}/{path}?batch=1",
            content=body,
            headers={"Content-Type": "application/json"},
        )
        return _unwrap_trpc(resp)

    async def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            host = urlparse(self.origin).hostname or ""
            self._client = httpx.AsyncClient(
                base_url=self.origin,
                timeout=httpx.Timeout(45.0),
                follow_redirects=False,
                transport=self.transport,
                headers={
                    "User-Agent": _UA,
                    "Accept": "application/json, text/plain, */*",
                    "Origin": self.origin,
                    "Referer": f"{self.origin}/auth/signin",
                },
            )
            if self.tenant_id:
                self._client.cookies.set("mw-tenant-id", self.tenant_id, domain=host)
        return self._client

    async def _reset_client(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                logger.exception("Error closing %s HTTP client (ignored)", self.provider_id)
            self._client = None
        self._authenticated = False
        self._user = {}
        self._accounts_raw = None
        self._valuation = None

    async def disconnect(self) -> None:
        await self._reset_client()


def _unwrap_trpc(resp: httpx.Response) -> Any:
    try:
        raw = resp.json()
    except Exception as exc:
        raise AppError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            f"Invalid tRPC response (HTTP {resp.status_code})",
            status_code=502,
        ) from exc
    if not isinstance(raw, list) or not raw:
        raise AppError(ErrorCode.PROVIDER_UNAVAILABLE, "Unexpected tRPC envelope", status_code=502)
    item = raw[0]
    if isinstance(item, dict) and "error" in item:
        return {"error": item["error"]}
    if isinstance(item, dict) and "result" in item:
        data = item["result"].get("data", {})
        if isinstance(data, dict) and "json" in data:
            return data["json"]
        return data
    return item


def _error_message(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    err = payload.get("error")
    if isinstance(err, dict):
        js = err.get("json") if isinstance(err.get("json"), dict) else err
        if isinstance(js, dict) and js.get("message"):
            return str(js["message"])[:500]
    if payload.get("message"):
        return str(payload["message"])[:500]
    return None
