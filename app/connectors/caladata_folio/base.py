"""Shared Caladata Folio / CitiTrader connector.

Subclass with ClassVars (provider_id, origin, approved_domains, …) and register
with ``@register_connector``. Used by Atlass Portfolios, SMADAC Securities, and
other white-label customer portals on the same stack.

Login: POST /folio/authCustomer (password = SHA-512(SHA-512(utf8)) hex) after
password-version probe ``?a=v``. Session cookies ``JSESSIONID`` + ``U_ID``.
Data plane: WebSocket ``wss://{host}/cftrader?id={userId}``.
Logout: GET ``/customers/logoutUser?e=ft`` to release the single-login lock.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime, timezone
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
    OrderType,
    PortfolioSummary,
    ProviderMetadata,
)
from app.core.errors import AppError, ErrorCode

from . import parser
from .paths import COMMON_BLOCKERS, FolioPaths, build_paths

logger = logging.getLogger(__name__)
SESSION_KEY = "api_session"
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)


def _hex_hlp85(password: str) -> str:
    h1 = hashlib.sha512(password.encode("utf-8")).hexdigest()
    return hashlib.sha512(h1.encode("utf-8")).hexdigest()


def _folio_account(acct: str, min_len: Any) -> str:
    """Folio order entry left-pads the trading account to the session width."""
    text = str(acct).strip()
    try:
        width = int(min_len or 0)
    except (TypeError, ValueError):
        width = 0
    if width > 0 and text.isdigit() and len(text) < width:
        return text.zfill(width)
    return text


class CaladataFolioConnector(BrokerConnector):
    """Subclass and set the ClassVars; register with @register_connector."""

    provider_id: ClassVar[str] = ""
    provider_name: ClassVar[str] = ""
    origin: ClassVar[str] = ""
    approved_domains: ClassVar[frozenset[str]] = frozenset()
    short_name: ClassVar[str] = ""
    username_label: ClassVar[str] = "Login ID"
    credential_description: ClassVar[str] = ""
    portal_label: ClassVar[str] = ""
    funding_broker_name: ClassVar[str] = ""
    contact_email: ClassVar[str] = ""
    extra_blockers: ClassVar[list[str]] = []
    implementation_status: ClassVar[ImplementationStatus] = ImplementationStatus.OPERATIONAL
    _paths: ClassVar[FolioPaths | None] = None

    transport: httpx.AsyncBaseTransport | None = None

    @classmethod
    def paths(cls) -> FolioPaths:
        if cls._paths is None:
            if not cls.origin:
                raise RuntimeError(f"{cls.__name__} missing origin")
            cls._paths = build_paths(cls.origin, extra_domains=cls.approved_domains)
        return cls._paths

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._cookies: dict[str, str] = {}
        self._authenticated = False
        self._settings: dict[str, Any] = {}
        self._dashboard: dict[str, Any] | None = None
        self._instruments_cache: list[dict[str, Any]] | None = None
        self._symbol_index: dict[str, tuple[dict[str, Any], dict[str, Any]]] | None = None
        self._holdings_cache: dict[str, list[NormalizedHolding]] = {}
        self._ws = None
        self._ws_lock = asyncio.Lock()
        self._def_id = 1

    def _label(self) -> str:
        return self.short_name or self.provider_name or self.provider_id

    @classmethod
    def metadata(cls) -> ProviderMetadata:
        portal = cls.portal_label or cls.origin.replace("https://", "")
        description = cls.credential_description or f"Login ID on {portal}"
        notes = COMMON_BLOCKERS + list(cls.extra_blockers)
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
                    description=description,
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
            approved_domains=sorted(cls.paths().approved_domains),
            notes=(
                "Caladata Folio CitiTrader (cookie session + WebSocket cftrader). "
                "Caveats: " + "; ".join(notes)
            ),
            operational=cls.implementation_status == ImplementationStatus.OPERATIONAL,
        )

    # ------------------------------------------------------------------ auth

    async def authenticate(
        self,
        credentials: dict[str, Any],
        options: dict[str, Any] | None = None,
    ) -> AuthResult:
        options = options or {}
        username = (credentials.get("username") or credentials.get("email") or "").strip()
        password = credentials.get("password") or ""
        label = self._label()
        try:
            session = options.get(SESSION_KEY)
            if isinstance(session, dict) and session.get("cookies") and session.get("settings"):
                if await self._resume_session(session):
                    return self._auth_success(f"Authenticated via stored {label} session", "session")

            if not username or not password:
                return AuthResult(success=False, status="failed", message="Login ID and password are required")

            await self._ensure_client()
            assert self._client is not None
            paths = self.paths()
            await self._raw("GET", paths.login_page)

            last_msg = "Authentication failed"
            hashed = _hex_hlp85(password)
            for attempt in range(20):
                try:
                    await self._raw("GET", paths.logout_user)
                except Exception:
                    pass
                await self._raw(
                    "POST",
                    paths.auth_validate,
                    content=f"un={username}",
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                auth = await self._raw(
                    "POST",
                    paths.auth_login,
                    content=f"un={username}&pw={hashed}",
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                text = (auth.text or "").strip()
                last_msg = text or last_msg
                if text.startswith("OK||OK"):
                    break
                if "logged in already" in text.lower() or not text:
                    await self._raw(
                        "POST",
                        paths.auth_override,
                        content=f"un={username}&pw={hashed}",
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                    )
                    await asyncio.sleep(min(30, 3 + attempt * 2))
                    continue
                if text.startswith("errmsg||"):
                    return AuthResult(success=False, status="failed", message=text.split("||", 1)[-1])
                return AuthResult(success=False, status="failed", message=text or "Authentication failed")
            else:
                return AuthResult(
                    success=False,
                    status="failed",
                    message=last_msg.split("||")[-1] if "||" in last_msg else last_msg,
                )

            wa = await self._raw("GET", paths.wa)
            settings = parser.parse_settings_from_wa_html(wa.text)
            if not settings.get("id"):
                return AuthResult(success=False, status="failed", message="Login succeeded but settings bootstrap missing")
            self._settings = settings
            self._authenticated = True
            try:
                await self._ensure_ws()
                dash = await self._ws_ask({"svc": "ftwsdshbrds", "inf": "all", "actn": "q"})
                if isinstance(dash, dict):
                    self._dashboard = dash
            except Exception:
                logger.exception("%s dashboard warm-up failed (non-fatal)", label)
            return self._auth_success("Authenticated successfully", "password")
        except AppError:
            raise
        except httpx.TimeoutException as exc:
            await self.disconnect()
            raise AppError(
                ErrorCode.AUTHENTICATION_TIMEOUT,
                f"{label} authentication timed out",
                status_code=503,
            ) from exc
        except Exception as exc:
            logger.exception("%s authenticate failed", label)
            await self.disconnect()
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                "Authentication attempt failed due to a provider or network error",
                status_code=503,
            ) from exc

    async def _resume_session(self, session: dict[str, Any]) -> bool:
        await self._ensure_client()
        cookies = session.get("cookies") or {}
        settings = session.get("settings") or {}
        if not isinstance(cookies, dict) or not cookies.get("JSESSIONID") or not cookies.get("U_ID"):
            return False
        if not isinstance(settings, dict) or not settings.get("id"):
            return False
        self._cookies = {str(k): str(v) for k, v in cookies.items()}
        self._settings = settings
        try:
            await self._ensure_ws()
            dash = await self._ws_ask({"svc": "ftwsdshbrds", "inf": "acct", "actn": "r"}, timeout=8.0)
            if isinstance(dash, dict) and ("acct" in dash or "bal" in dash):
                self._authenticated = True
                self._dashboard = dash if "acct" in dash else {"acct": dash}
                return True
            return False
        except Exception:
            return False

    def _auth_success(self, message: str, mode: str) -> AuthResult:
        self._authenticated = True
        return AuthResult(
            success=True,
            status="authenticated",
            message=message,
            session_metadata={"auth_mode": mode, "user_id": self._settings.get("id")},
            options_patch={SESSION_KEY: self._session_blob()},
        )

    def _session_blob(self) -> dict[str, Any]:
        return {
            "cookies": dict(self._cookies),
            "settings": dict(self._settings),
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }

    def _capture_cookies(self) -> None:
        if self._client is None:
            return
        for cookie in self._client.cookies.jar:
            self._cookies[cookie.name] = cookie.value

    # -------------------------------------------------------------- portfolio

    async def get_accounts(self) -> list[NormalizedAccount]:
        self._require_auth()
        return parser.accounts_from_settings(self._settings)

    async def get_holdings(self, account: NormalizedAccount) -> list[NormalizedHolding]:
        self._require_auth()
        key = account.external_account_id
        if key in self._holdings_cache:
            return self._holdings_cache[key]
        rows = await self._portfolio_rows(account.external_account_id)
        holdings = parser.holdings_from_portfolio_rows(rows)
        if not holdings:
            dash = await self._dashboard_all()
            holdings = parser.holdings_from_pf_summary(dash)
        self._holdings_cache[key] = holdings
        return holdings

    async def get_cash_balance(self, account: NormalizedAccount) -> Decimal | None:
        self._require_auth()
        dash = await self._dashboard_all()
        return parser.cash_from_dashboard(dash)

    async def get_portfolio_summary(self, account: NormalizedAccount) -> PortfolioSummary | None:
        self._require_auth()
        dash = await self._dashboard_all()
        cash = parser.cash_from_dashboard(dash)
        return parser.summary_from_dashboard(dash, cash=cash)

    async def get_transactions(self, account: NormalizedAccount) -> list[NormalizedTransaction]:
        return []

    async def _dashboard_all(self) -> dict[str, Any]:
        if self._dashboard is not None:
            return self._dashboard
        resp = await self._ws_ask({"svc": "ftwsdshbrds", "inf": "all", "actn": "q"})
        if not isinstance(resp, dict):
            raise AppError(
                ErrorCode.PORTFOLIO_EXTRACTION_FAILED,
                f"{self._label()} dashboard response unexpected",
                status_code=502,
            )
        self._dashboard = resp
        return resp

    async def _portfolio_rows(self, acct: str) -> list[dict[str, Any]]:
        session = await self._trading_session()
        s_id = session.get("value") or "1"
        x_id = session.get("xId") or session.get("mktId") or 1
        acct_values: list[Any] = [acct]
        if str(acct).isdigit():
            acct_values.append(int(acct))
        queries: list[dict[str, Any]] = []
        for acct_value in acct_values:
            queries.append({"acct": acct_value, "sId": str(s_id), "xId": x_id, "mktSeg": "-"})
            queries.append({"acct": acct_value, "sId": s_id, "xId": str(x_id), "mktSeg": "-"})
        queries.extend(
            [
                {},
                {"acct": int(acct) if str(acct).isdigit() else acct},
                {"acct": acct, "sId": "1", "xId": "1"},
            ]
        )
        empty: list[dict[str, Any]] = []
        for query in queries:
            try:
                resp = await self._ws_ask(
                    {"svc": "ftwspfs", "actn": "q", "inf": "lst", "query": query, "start": 0, "count": 200},
                    timeout=12.0,
                )
            except AppError:
                continue
            if isinstance(resp, list):
                rows = [r for r in resp if isinstance(r, dict)]
                if rows:
                    return rows
                empty = rows
        return empty

    # --------------------------------------------------------------- deposits

    async def get_deposit_instructions(self) -> DepositInstructions:
        self._require_auth()
        broker = self.funding_broker_name or self.provider_name or self._label()
        return parser.deposit_instructions_from_settings(
            self._settings,
            broker_name=broker,
            contact_email=self.contact_email,
        )

    # ---------------------------------------------------------- instruments

    async def list_markets(self) -> list[MarketInfo]:
        self._require_auth()
        try:
            resp = await self._ws_ask({"svc": "ftwsexchs", "inf": "slct", "actn": "r"})
            return parser.markets_from_exchange_select(resp)
        except AppError:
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
        return parser.instruments_from_mde(
            rows,
            market_id=market_id or self.paths().default_market,
            search=search,
            page=page,
            per_page=per_page,
        )

    async def _all_instruments(self) -> list[dict[str, Any]]:
        if self._instruments_cache is not None:
            return self._instruments_cache
        resp = await self._ws_ask({"svc": "ftwsmds", "inf": "mde", "actn": "q"}, timeout=20.0)
        self._instruments_cache = [r for r in resp if isinstance(r, dict)] if isinstance(resp, list) else []
        return self._instruments_cache

    async def _symbol_record(
        self, symbol: str, s_id: str, x_id: Any
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Board + instrument from the Folio symbol list (``ftwssls`` / ``qlst``)."""
        if self._symbol_index is None:
            index: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
            try:
                segs = await self._ws_ask(
                    {"svc": "ftwsmss", "actn": "r", "inf": "slct", "sId": str(s_id), "blnkOptn": True},
                    timeout=12.0,
                )
            except AppError:
                segs = []
            for seg in segs if isinstance(segs, list) else []:
                if not isinstance(seg, dict):
                    continue
                board = seg.get("value")
                if board in (None, "", "-"):
                    continue
                try:
                    rows = await self._ws_ask(
                        {"svc": "ftwssls", "inf": "qlst", "actn": "q", "mktSeg": board, "xId": x_id},
                        timeout=20.0,
                    )
                except AppError:
                    continue
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    label = str(row.get("label") or row.get("id") or "").strip().upper()
                    if label:
                        index[label] = (seg, row)
            self._symbol_index = index
        return self._symbol_index.get(symbol.upper(), (None, None))

    async def _trading_session(self) -> dict[str, Any]:
        try:
            resp = await self._ws_ask(
                {"svc": "ftwsfes", "inf": "snlst", "actn": "r", "on": True},
                timeout=10.0,
            )
        except AppError:
            return {}
        if isinstance(resp, list) and resp and isinstance(resp[0], dict):
            return resp[0]
        return {}

    # ----------------------------------------------------------------- orders

    async def place_order(self, order: OrderRequest) -> OrderResult:
        self._require_auth()
        label = self._label()
        symbol = (order.symbol or "").strip().upper()
        if not symbol:
            raise AppError(ErrorCode.VALIDATION_ERROR, "symbol is required", status_code=422)
        if order.quantity is None or order.quantity <= 0:
            raise AppError(ErrorCode.VALIDATION_ERROR, "quantity (shares) must be positive", status_code=422)
        if order.order_type == OrderType.LIMIT and (order.limit_price is None or order.limit_price <= 0):
            raise AppError(ErrorCode.VALIDATION_ERROR, "limit_price is required for limit orders", status_code=422)

        accts = self._settings.get("tradeAccounts") or []
        acct = order.account_external_id or (str(accts[0]) if accts else None)
        if not acct:
            raise AppError(ErrorCode.ACCOUNT_NOT_FOUND, f"No {label} trading account found", status_code=404)

        side = "1" if order.side.value.lower() == "buy" else "2"
        is_trader = bool(self._settings.get("isTrader"))
        session = await self._trading_session()
        if not session.get("value"):
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"No open {label} trading session (market closed or FIX session down)",
                status_code=422,
            )
        s_id = str(session["value"])
        x_id = session.get("xId") or session.get("mktId") or "1"
        mkt_id = session.get("mktId") or x_id
        board, instrument = await self._symbol_record(symbol, s_id, x_id)
        payload: dict[str, Any] = {
            "svc": "ftwsoms" if is_trader else "ftwsmndts",
            "actn": "c",
            "acct": _folio_account(str(acct), session.get("minAcctNoLen")),
            "symbl": str((instrument or {}).get("label") or symbol),
            "sId": s_id,
            "xId": str(x_id),
            "mktId": str((instrument or {}).get("mktId") or mkt_id),
            "mktSeg": str((board or {}).get("value") or "EQTY"),
            "side": side,
            "qty": str(int(order.quantity)),
            "ordType": "2" if order.order_type == OrderType.LIMIT else "1",
            "lmtPx": str(order.limit_price) if order.limit_price is not None else "",
            "tif": "0",
            "pxType": "2" if order.order_type == OrderType.LIMIT else "1",
            "sectype": str((board or {}).get("sectype") or "1"),
        }
        if instrument and instrument.get("src") not in (None, ""):
            payload["secIDSrc"] = instrument["src"]
        if order.limit_price is not None and order.quantity is not None:
            payload["cons"] = str((order.limit_price * order.quantity).quantize(Decimal("0.01")))
        if not is_trader:
            payload["inf"] = "mndts"

        resp = await self._ws_ask(payload, timeout=20.0)
        if isinstance(resp, dict) and str(resp.get("dOp") or "").upper() == "WARNING":
            override = dict(payload)
            if str(resp.get("dCx") or "").upper() == "KYC":
                override["ovrdKyc"] = True
            else:
                override["ovrdOrd"] = True
            resp = await self._ws_ask(override, timeout=20.0)

        if isinstance(resp, dict) and str(resp.get("dOp") or "").upper() == "ERROR":
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                str(resp.get("msg") or f"{label} rejected the order"),
                status_code=422,
                details={"broker": resp},
            )
        order_id = None
        if isinstance(resp, dict):
            order_id = str(resp.get("id") or resp.get("ordId") or resp.get("cloid") or resp.get("mndtId") or "") or None
        return OrderResult(
            external_order_id=order_id,
            status="submitted",
            symbol=symbol,
            side=order.side,
            message=f"Order submitted via {label} CitiTrader",
            raw=resp if isinstance(resp, dict) else {"resp": resp},
        )

    # -------------------------------------------------------------- lifecycle

    async def test_connection(self) -> AuthResult:
        label = self._label()
        try:
            await self._ensure_client()
            resp = await self._raw("GET", self.paths().login_page)
            ok = resp.status_code < 500
            return AuthResult(
                success=ok,
                status="authenticated" if ok else "failed",
                message=f"{label} portal reachable" if ok else f"{label} returned HTTP {resp.status_code}",
            )
        except Exception:
            logger.exception("%s test_connection failed", label)
            return AuthResult(success=False, status="failed", message=f"Unable to reach {label}")
        finally:
            await self.disconnect()

    async def disconnect(self) -> None:
        label = self._label()
        try:
            if self._cookies.get("JSESSIONID"):
                await self._ensure_client()
                await self._raw("GET", self.paths().logout_user)
        except Exception:
            logger.exception("%s logoutUser failed (ignored)", label)
        await self._close_ws()
        self._authenticated = False
        self._cookies = {}
        self._settings = {}
        self._dashboard = None
        self._instruments_cache = None
        self._symbol_index = None
        self._holdings_cache = {}
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                logger.exception("Error closing %s HTTP client (ignored)", label)
            finally:
                self._client = None

    # --------------------------------------------------------------- HTTP/WS

    def _require_auth(self) -> None:
        if not self._authenticated or not self._cookies.get("JSESSIONID"):
            raise AppError(
                ErrorCode.INVALID_CREDENTIALS,
                f"Not authenticated with {self._label()}",
                status_code=401,
            )

    def _host_allowed(self, url: str) -> bool:
        return (urlparse(url).hostname or "").lower() in self.paths().approved_domains

    async def _ensure_client(self) -> None:
        if self._client is not None:
            return
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, connect=20.0),
            follow_redirects=True,
            headers={"User-Agent": _UA, "Accept": "text/html,application/json,*/*"},
            transport=self.transport,
        )
        domain = self.paths().cookie_domain
        for k, v in self._cookies.items():
            self._client.cookies.set(k, v, domain=domain)

    async def _raw(
        self,
        method: str,
        url: str,
        *,
        data: dict[str, Any] | None = None,
        content: str | bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        if not self._host_allowed(url) and not url.startswith("wss://"):
            if urlparse(url).scheme in {"http", "https"}:
                raise AppError(
                    ErrorCode.NAVIGATION_BLOCKED,
                    "Request blocked: host not in provider allow-list",
                    status_code=400,
                )
        await self._ensure_client()
        assert self._client is not None
        domain = self.paths().cookie_domain
        for k, v in self._cookies.items():
            self._client.cookies.set(k, v, domain=domain)
        resp = await self._client.request(method, url, data=data, content=content, headers=headers)
        self._capture_cookies()
        return resp

    async def _ensure_ws(self) -> None:
        if self._ws is not None:
            return
        try:
            import websockets
        except ImportError as exc:
            raise AppError(
                ErrorCode.PROVIDER_UNAVAILABLE,
                f"{self._label()} connector requires the 'websockets' package",
                status_code=503,
            ) from exc
        user_id = self._settings.get("id")
        if not user_id:
            raise AppError(
                ErrorCode.INVALID_CREDENTIALS,
                f"{self._label()} session missing user id",
                status_code=401,
            )
        cookie_header = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        paths = self.paths()
        url = f"{paths.ws}?id={user_id}"
        self._ws = await websockets.connect(
            url,
            additional_headers={
                "Cookie": cookie_header,
                "Origin": paths.base,
                "User-Agent": _UA,
            },
            max_size=20_000_000,
            open_timeout=20,
        )

    async def _close_ws(self) -> None:
        if self._ws is None:
            return
        try:
            await self._ws.close()
        except Exception:
            logger.exception("Error closing %s websocket (ignored)", self._label())
        finally:
            self._ws = None

    async def _ws_ask(self, payload: dict[str, Any], *, timeout: float = 12.0) -> Any:
        label = self._label()
        async with self._ws_lock:
            await self._ensure_ws()
            assert self._ws is not None
            def_id = self._def_id
            self._def_id += 1
            body = {**payload, "defId": def_id}
            fut: asyncio.Future = asyncio.get_running_loop().create_future()

            async def reader() -> None:
                assert self._ws is not None
                while True:
                    raw = await self._ws.recv()
                    try:
                        msg = json.loads(raw)
                    except Exception:
                        continue
                    if msg.get("type") == "defReq" and msg.get("defId") == def_id:
                        if not fut.done():
                            fut.set_result(msg)
                        return

            task = asyncio.create_task(reader())
            try:
                await self._ws.send(json.dumps(body))
                msg = await asyncio.wait_for(fut, timeout=timeout)
            except asyncio.TimeoutError as exc:
                task.cancel()
                await self._close_ws()
                raise AppError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    f"{label} WebSocket request timed out ({payload.get('svc')}/{payload.get('inf')})",
                    status_code=504,
                ) from exc
            except Exception as exc:
                task.cancel()
                await self._close_ws()
                raise AppError(
                    ErrorCode.PROVIDER_UNAVAILABLE,
                    f"{label} WebSocket error: {exc}",
                    status_code=502,
                ) from exc
            finally:
                if not task.done():
                    task.cancel()

            resp = msg.get("resp")
            if isinstance(resp, dict) and str(resp.get("dOp") or "").upper() == "ERROR":
                return resp
            return resp
