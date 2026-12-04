"""Capital Express authenticated-HTTP connector.

Implementation status: SCAFFOLDED (2026-11-23)
----------------------------------------------
Same-origin BFF at app.capexng.com. Login shape and portfolio routes were
taken from the SPA. A live login could not be completed: POST /api/auth/login
returned HTTP 502 ``Login failed`` for the supplied account and for a wrong
password, and the other portfolio routes failed the same way.
"""

from __future__ import annotations

import logging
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
    InstrumentListResult,
    MarketInfo,
    NormalizedAccount,
    NormalizedHolding,
    NormalizedTransaction,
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


@register_connector("capex")
class CapexConnector(BrokerConnector):
    provider_id = "capex"
    provider_name = "Capital Express"

    transport: httpx.AsyncBaseTransport | None = None

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._token: str | None = None
        self._refresh_token: str | None = None
        self._user: dict[str, Any] = {}
        self._authenticated = False
        self._password_creds: dict[str, str] | None = None
        self._dashboard: dict[str, Any] | None = None
        self._profile: dict[str, Any] | None = None
        self._cscs: dict[str, Any] | None = None

    @classmethod
    def metadata(cls) -> ProviderMetadata:
        return ProviderMetadata(
            provider_id="capex",
            provider_name="Capital Express",
            connector_type=ConnectorType.AUTHENTICATED_HTTP,
            implementation_status=ImplementationStatus.SCAFFOLDED,
            auth_methods=[AuthMethod.USERNAME_PASSWORD],
            required_credential_fields=[
                CredentialField(
                    name="username",
                    label="Email",
                    field_type="string",
                    required=True,
                    secret=False,
                    description="Email used on app.capexng.com",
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
                DataCapability.INSTRUMENTS,
            ],
            approved_domains=sorted(api_paths.APPROVED_DOMAINS),
            notes=(
                "Authenticated HTTP against the Capex Next.js BFF (app.capexng.com). "
                "Caveats: " + "; ".join(api_paths.INTEGRATION_BLOCKERS)
            ),
            operational=False,
        )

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

        session = options.get(SESSION_KEY) if isinstance(options.get(SESSION_KEY), dict) else None
        if isinstance(session, dict) and session.get("access"):
            self._apply_login_data(
                {
                    "access": session.get("access"),
                    "refresh": session.get("refresh"),
                    **(session.get("user") if isinstance(session.get("user"), dict) else {}),
                }
            )
            try:
                await self._ensure_client()
                await self._establish_session()
                await self._load_profile()
                self._authenticated = True
                return self._auth_success("Authenticated via stored Capex session", "session")
            except Exception:
                logger.info("capex stored session invalid; falling back to password login")
                self._token = None

        if not username or not password:
            return AuthResult(success=False, status="failed", message="Email and password are required")

        try:
            await self._ensure_client()
            assert self._client is not None
            resp = await self._client.post(
                api_paths.LOGIN,
                json={"email": username, "password": password},
                headers=self._headers(auth=False),
            )
            body = self._json_body(resp)
            data = body.get("data") if isinstance(body.get("data"), dict) else None
            access = data.get("access") if isinstance(data, dict) else None
            if resp.status_code >= 400 or not access:
                return self._login_failure(resp.status_code, body)
            self._apply_login_data(data or {})
            await self._establish_session()
            self._authenticated = True
            return self._auth_success("Authenticated successfully", "password")
        except httpx.TimeoutException as exc:
            raise AppError(
                ErrorCode.AUTHENTICATION_TIMEOUT,
                "Capital Express authentication timed out",
                status_code=503,
            ) from exc
        except AppError:
            raise
        except Exception as exc:
            logger.exception("capex authenticate failed")
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "Authentication attempt failed due to a provider or network error",
                status_code=503,
            ) from exc

    def _login_failure(self, status: int, body: dict[str, Any]) -> AuthResult:
        message = str(body.get("message") or f"Login failed (HTTP {status})")
        # The BFF uses 502 when its upstream is unreachable, for bad passwords too.
        if status >= 500:
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"Capital Express login is unavailable ({message})",
                status_code=503,
                details={"broker": body},
            )
        return AuthResult(success=False, status="failed", message=message)

    def _apply_login_data(self, data: dict[str, Any]) -> None:
        access = data.get("access")
        if access:
            self._token = str(access)
        refresh = data.get("refresh")
        if refresh:
            self._refresh_token = str(refresh)
        self._user = {
            "uid": data.get("uid") or self._user.get("uid"),
            "email": data.get("email") or self._user.get("email"),
            "first_name": data.get("first_name") or self._user.get("first_name"),
            "last_name": data.get("last_name") or self._user.get("last_name"),
            "account_type": data.get("account_type") or self._user.get("account_type"),
            "kyc_status": data.get("kyc_status", self._user.get("kyc_status")),
            "is_email_verified": data.get("is_email_verified", self._user.get("is_email_verified")),
            "avatar_url": data.get("avatar_url") or self._user.get("avatar_url"),
        }

    def _auth_success(self, message: str, mode: str) -> AuthResult:
        return AuthResult(
            success=True,
            status="authenticated",
            message=message,
            session_metadata={
                "auth_mode": mode,
                "user_id": self._user.get("uid"),
                "email": self._user.get("email"),
            },
            options_patch={SESSION_KEY: self._session_blob()},
        )

    def _session_blob(self) -> dict[str, Any]:
        return {
            "access": self._token,
            "refresh": self._refresh_token,
            "user": {
                "uid": self._user.get("uid"),
                "email": self._user.get("email"),
                "first_name": self._user.get("first_name"),
                "last_name": self._user.get("last_name"),
                "account_type": self._user.get("account_type"),
            },
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }

    async def _establish_session(self) -> None:
        """Mirror the SPA: Auth.js credentials callback stores the access token in the session cookie."""
        if not self._token:
            return
        await self._ensure_client()
        assert self._client is not None
        try:
            csrf_resp = await self._client.get(api_paths.CSRF, headers=self._headers(auth=False))
            csrf_body = self._json_body(csrf_resp)
            form = {
                "csrfToken": str(csrf_body.get("csrfToken") or ""),
                "access": self._token,
                "refresh": self._refresh_token or "",
                "uid": str(self._user.get("uid") or ""),
                "email": str(self._user.get("email") or ""),
                "first_name": str(self._user.get("first_name") or ""),
                "last_name": str(self._user.get("last_name") or ""),
                "is_email_verified": str(self._user.get("is_email_verified") or ""),
                "account_type": str(self._user.get("account_type") or ""),
                "kyc_status": "" if self._user.get("kyc_status") is None else str(self._user.get("kyc_status")),
                "avatar_url": str(self._user.get("avatar_url") or ""),
                "callbackUrl": f"{api_paths.APP_ORIGIN}/dashboard",
                "redirect": "false",
                "json": "true",
            }
            headers = self._headers(auth=False)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            headers["X-Auth-Return-Redirect"] = "1"
            resp = await self._client.post(api_paths.CREDENTIALS_CALLBACK, data=form, headers=headers)
            if resp.status_code >= 400:
                logger.info("capex auth.js callback returned HTTP %s", resp.status_code)
        except Exception:
            logger.info("capex auth.js session setup failed; bearer token will still be sent")

    async def _load_profile(self) -> None:
        body = await self._api("GET", api_paths.PROFILE)
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Capital Express profile unavailable", status_code=401)
        self._profile = data
        user = data.get("user") if isinstance(data.get("user"), dict) else data
        if isinstance(user, dict):
            self._user = {**self._user, **{k: v for k, v in user.items() if v not in (None, "")}}

    async def get_accounts(self) -> list[NormalizedAccount]:
        self._require_auth()
        profile = await self._profile_cached()
        cscs = await self._cscs_cached()
        dashboard = await self._dashboard_cached()
        cash = parser.cash_from_dashboard(dashboard)
        return [
            parser.account_from_profile(
                profile,
                user_id=str(self._user.get("uid") or "") or None,
                cash=cash,
                cscs_number=parser.cscs_number(cscs),
            )
        ]

    async def get_holdings(self, account: NormalizedAccount) -> list[NormalizedHolding]:
        self._require_auth()
        del account  # Capex exposes one customer portfolio.
        holdings: list[NormalizedHolding] = []
        errors: list[AppError] = []
        for path, asset_type in (
            (api_paths.MUTUAL_SUBSCRIPTIONS, "mutual_fund"),
            (api_paths.IPO_SUBSCRIPTIONS, "ipo"),
        ):
            try:
                body = await self._api("GET", path)
            except AppError as exc:
                errors.append(exc)
                continue
            data = body.get("data") if isinstance(body, dict) else None
            holdings.extend(parser.holdings_from_rows(parser.as_rows(data), asset_type=asset_type))
        dashboard = await self._dashboard_cached()
        holdings.extend(parser.holdings_from_rows(parser.as_rows(dashboard), asset_type="equity"))
        if not holdings and errors:
            raise errors[0]
        return holdings

    async def get_cash_balance(self, account: NormalizedAccount) -> Decimal | None:
        self._require_auth()
        del account
        return parser.cash_from_dashboard(await self._dashboard_cached())

    async def get_portfolio_summary(self, account: NormalizedAccount) -> PortfolioSummary | None:
        self._require_auth()
        del account
        dashboard = await self._dashboard_cached()
        return parser.summary_from_dashboard(dashboard)

    async def get_transactions(self, account: NormalizedAccount) -> list[NormalizedTransaction]:
        del account
        return []

    async def list_markets(self) -> list[MarketInfo]:
        self._require_auth()
        return [
            MarketInfo(market_id="FUNDS", name="Capital Express mutual funds", currency="NGN"),
            MarketInfo(market_id="IPO", name="Capital Express IPOs", currency="NGN"),
        ]

    async def list_instruments(
        self,
        *,
        market_id: str | None = None,
        search: str | None = None,
        page: int = 1,
        per_page: int = 100,
    ) -> InstrumentListResult:
        self._require_auth()
        market = (market_id or "FUNDS").upper()
        if market == "IPO":
            body = await self._api("GET", api_paths.IPOS)
            asset_type = "ipo"
        else:
            market = "FUNDS"
            body = await self._api("GET", api_paths.MUTUAL_FUNDS)
            asset_type = "mutual_fund"
        data = body.get("data") if isinstance(body, dict) else None
        rows = parser.as_rows(data)
        matched = parser.instruments_from_rows(
            rows,
            market_id=market,
            asset_type=asset_type,
            search=search,
            page=1,
            per_page=max(len(rows), 1),
        )
        page_rows = matched if page == 1 and per_page >= len(matched) else parser.instruments_from_rows(
            rows,
            market_id=market,
            asset_type=asset_type,
            search=search,
            page=page,
            per_page=per_page,
        )
        return parser.instrument_page(
            page_rows,
            market_id=market,
            total=len(matched),
            page=page,
            per_page=per_page,
        )

    async def _profile_cached(self) -> dict[str, Any]:
        if self._profile is None:
            await self._load_profile()
        return self._profile or {}

    async def _dashboard_cached(self) -> dict[str, Any] | None:
        if self._dashboard is not None:
            return self._dashboard
        try:
            body = await self._api("GET", api_paths.DASHBOARD)
        except AppError as exc:
            logger.warning("capex dashboard unavailable: %s", exc.message)
            self._dashboard = {}
            return self._dashboard
        data = body.get("data") if isinstance(body, dict) else None
        self._dashboard = data if isinstance(data, dict) else {}
        return self._dashboard

    async def _cscs_cached(self) -> dict[str, Any] | None:
        if self._cscs is not None:
            return self._cscs
        try:
            body = await self._api("GET", api_paths.CSCS_ACCOUNT)
        except AppError as exc:
            logger.warning("capex cscs account unavailable: %s", exc.message)
            self._cscs = {}
            return self._cscs
        data = body.get("data") if isinstance(body, dict) else None
        self._cscs = data if isinstance(data, dict) else {}
        return self._cscs

    async def test_connection(self) -> AuthResult:
        try:
            await self._ensure_client()
            assert self._client is not None
            resp = await self._client.get(api_paths.APP_ORIGIN + "/auth/signin", headers={"User-Agent": _USER_AGENT})
            ok = resp.status_code < 500
            return AuthResult(
                success=ok,
                status="authenticated" if ok else "failed",
                message="Capital Express portal reachable" if ok else f"HTTP {resp.status_code}",
            )
        except Exception:
            logger.exception("capex test_connection failed")
            return AuthResult(success=False, status="failed", message="Unable to reach Capital Express")
        finally:
            await self.disconnect()

    async def disconnect(self) -> None:
        self._authenticated = False
        self._dashboard = None
        self._profile = None
        self._cscs = None
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                logger.exception("Error closing capex HTTP client (ignored)")
            finally:
                self._client = None

    def _require_auth(self) -> None:
        if not self._authenticated or not self._token:
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Not authenticated with Capital Express", status_code=401)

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

    def _headers(self, *, auth: bool) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Origin": api_paths.APP_ORIGIN,
            "Referer": f"{api_paths.APP_ORIGIN}/",
            "User-Agent": _USER_AGENT,
        }
        if auth and self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _json_body(self, resp: httpx.Response) -> dict[str, Any]:
        try:
            body = resp.json() if resp.content else {}
        except Exception:
            body = {"raw": (resp.text or "")[:1000]}
        return body if isinstance(body, dict) else {"data": body}

    async def _password_relogin(self) -> None:
        assert self._password_creds is not None
        assert self._client is not None
        resp = await self._client.post(
            api_paths.LOGIN,
            json={
                "email": self._password_creds["username"],
                "password": self._password_creds["password"],
            },
            headers=self._headers(auth=False),
        )
        body = self._json_body(resp)
        data = body.get("data") if isinstance(body.get("data"), dict) else None
        access = data.get("access") if isinstance(data, dict) else None
        if resp.status_code >= 400 or not access:
            if resp.status_code >= 500:
                raise AppError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    "Capital Express login is unavailable",
                    status_code=503,
                )
            raise AppError(ErrorCode.INVALID_CREDENTIALS, "Capital Express re-login failed", status_code=401)
        self._apply_login_data(data or {})
        await self._establish_session()

    async def _api(self, method: str, path: str) -> Any:
        await self._ensure_client()
        assert self._client is not None
        if path.startswith("http") and not _host_allowed(path):
            raise AppError(ErrorCode.PROVIDER_UNAVAILABLE, "URL not on Capital Express allow-list", status_code=502)

        async def _once() -> httpx.Response:
            assert self._client is not None
            return await self._client.request(method, path, headers=self._headers(auth=True))

        resp = await _once()
        if resp.status_code in {401, 403} and self._password_creds:
            await self._password_relogin()
            resp = await _once()
        body = self._json_body(resp)
        if resp.status_code >= 500 or (isinstance(body, dict) and body.get("success") is False and resp.status_code >= 400):
            message = str(body.get("message") or f"Capital Express returned HTTP {resp.status_code}")
            code = ErrorCode.PROVIDER_UNAVAILABLE if resp.status_code >= 500 else ErrorCode.VALIDATION_ERROR
            status = 503 if resp.status_code >= 500 else 422
            raise AppError(code, message, status_code=status, details={"broker": body})
        if resp.status_code >= 400:
            message = str(body.get("message") or f"Capital Express request failed (HTTP {resp.status_code})")
            raise AppError(ErrorCode.VALIDATION_ERROR, message, status_code=422, details={"broker": body})
        return body
