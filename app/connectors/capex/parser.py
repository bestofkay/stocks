"""Pure parsers: Capex BFF JSON -> normalized models.

Profile, CSCS, and payout-bank fields match the SPA. Dashboard, mutual-fund,
and IPO payloads were not captured live (upstream 502), so those parsers accept
the key names the rest of this codebase already uses plus the labels the Capex
UI renders.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.connectors.models import (
    InstrumentListResult,
    MarketInstrument,
    NormalizedAccount,
    NormalizedHolding,
    PortfolioSummary,
)


def to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, dict):
        for key in ("amount", "value", "balance"):
            if key in value:
                return to_decimal(value.get(key))
        return None
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip().replace(",", "").replace("₦", "").replace("NGN", "")
    if not text or text in {"-", "—", "N/A", "null", ""}:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _first(row: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in row and row.get(key) not in (None, ""):
            return row.get(key)
    return None


def _text(row: dict[str, Any], keys: tuple[str, ...]) -> str:
    value = _first(row, keys)
    return str(value).strip() if value is not None else ""


def as_rows(payload: Any) -> list[dict[str, Any]]:
    """Pull a list of objects out of a BFF ``data`` payload."""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if not isinstance(payload, dict):
        return []
    preferred = (
        "subscriptions",
        "holdings",
        "positions",
        "funds",
        "items",
        "results",
        "orders",
        "redemptions",
        "ipos",
        "data",
    )
    for key in preferred:
        value = payload.get(key)
        if isinstance(value, list):
            return [row for row in value if isinstance(row, dict)]
    for value in payload.values():
        if isinstance(value, list) and value and all(isinstance(row, dict) for row in value):
            return list(value)
    return []


def _find_decimal(payload: Any, keys: tuple[str, ...]) -> Decimal | None:
    if not isinstance(payload, dict):
        return None
    direct = to_decimal(_first(payload, keys))
    if direct is not None:
        return direct
    for value in payload.values():
        if isinstance(value, dict):
            nested = to_decimal(_first(value, keys))
            if nested is not None:
                return nested
    return None


def account_from_profile(
    profile: dict[str, Any] | None,
    *,
    user_id: str | None = None,
    cash: Decimal | None = None,
    cscs_number: str | None = None,
) -> NormalizedAccount:
    profile = profile or {}
    user = profile.get("user") if isinstance(profile.get("user"), dict) else profile
    first = _text(user, ("first_name", "firstName"))
    last = _text(user, ("last_name", "lastName"))
    email = _text(user, ("email",))
    name = " ".join(part for part in (first, last) if part).strip() or email or "Capital Express"
    ext = str(user.get("uid") or user.get("id") or user_id or email or "capex")
    account_type = _text(user, ("account_type", "accountType")) or "brokerage"
    if cscs_number and cscs_number not in name:
        name = f"{name} (CSCS {cscs_number})"
    return NormalizedAccount(
        external_account_id=ext,
        account_name=name,
        account_type=account_type,
        currency="NGN",
        cash_balance=cash,
    )


def cash_from_dashboard(payload: Any) -> Decimal | None:
    return _find_decimal(
        payload,
        (
            "cash_balance",
            "available_cash",
            "available_balance",
            "wallet_balance",
            "cash",
            "balance",
        ),
    )


def summary_from_dashboard(payload: Any, *, cash: Decimal | None = None) -> PortfolioSummary | None:
    if not isinstance(payload, dict):
        return None
    market = _find_decimal(
        payload,
        (
            "total_market_value",
            "total_value",
            "portfolio_value",
            "market_value",
            "current_valuation",
            "net_worth",
            "valuation",
        ),
    )
    cost = _find_decimal(payload, ("total_cost_basis", "cost_basis", "total_cost", "invested_amount"))
    if cash is None:
        cash = cash_from_dashboard(payload)
    if market is None and cost is None and cash is None:
        return None
    pnl = (market - cost) if market is not None and cost is not None else None
    return PortfolioSummary(
        total_market_value=market,
        total_cost_basis=cost,
        cash_value=cash,
        unrealized_pnl=pnl,
        currency="NGN",
        valuation_source="broker_supplied",
    )


def holdings_from_rows(rows: list[dict[str, Any]] | None, *, asset_type: str) -> list[NormalizedHolding]:
    if not isinstance(rows, list):
        return []
    out: list[NormalizedHolding] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = _text(row, ("symbol", "ticker", "fund_code", "security_code", "code")).upper()
        name = _text(
            row,
            ("fund_name", "security_name", "product_name", "name", "title", "company_name", "ipo_name"),
        )
        if not symbol and not name:
            continue
        if not symbol:
            symbol = name.upper()
        if not name:
            name = symbol
        qty = to_decimal(_first(row, ("units", "quantity", "quantity_held", "unit_balance", "shares")))
        price = to_decimal(_first(row, ("nav", "current_price", "unit_price", "offer_price", "price", "last_price")))
        mv = to_decimal(_first(row, ("current_value", "market_value", "valuation", "value", "amount")))
        if mv is None and qty is not None and price is not None:
            mv = qty * price
        cost_per = to_decimal(_first(row, ("cost_price", "average_cost", "average_price", "cost_basis")))
        cost = (qty * cost_per) if qty is not None and cost_per is not None else to_decimal(
            _first(row, ("total_cost", "invested_amount"))
        )
        pnl = to_decimal(_first(row, ("gain", "unrealized_pnl", "profit")))
        if pnl is None and mv is not None and cost is not None:
            pnl = mv - cost
        out.append(
            NormalizedHolding(
                symbol=symbol,
                security_name=name,
                asset_type=asset_type,
                quantity=qty,
                average_cost=cost_per,
                cost_basis=cost,
                current_price=price,
                market_value=mv,
                unrealized_pnl=pnl,
                currency="NGN",
                security_identifier=f"symbol:{symbol}:NGN",
            )
        )
    return out


def cscs_number(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    number = _text(payload, ("cscs_number", "cscsAccountNumber", "account_number"))
    return number or None


def instruments_from_rows(
    rows: list[dict[str, Any]],
    *,
    market_id: str,
    asset_type: str,
    search: str | None = None,
    page: int = 1,
    per_page: int = 100,
) -> list[MarketInstrument]:
    q = (search or "").strip().upper()
    found: list[MarketInstrument] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = _text(row, ("symbol", "ticker", "fund_code", "code")).upper()
        name = _text(row, ("fund_name", "name", "product_name", "title", "company_name", "security_name"))
        if not symbol and not name:
            continue
        if not symbol:
            symbol = name.upper()
        if not name:
            name = symbol
        if q and q not in symbol and q not in name.upper():
            continue
        found.append(
            MarketInstrument(
                symbol=symbol,
                name=name,
                market_id=market_id,
                currency="NGN",
                last_price=to_decimal(_first(row, ("nav", "offer_price", "current_price", "price", "last_price"))),
                asset_type=asset_type,
                provider_instrument_id=_text(row, ("uid", "id", "ipo_uid")) or None,
            )
        )
    page = max(1, page)
    per_page = max(1, min(per_page, 500))
    start = (page - 1) * per_page
    return found[start : start + per_page]


def instrument_page(
    instruments: list[MarketInstrument],
    *,
    market_id: str,
    total: int,
    page: int,
    per_page: int,
) -> InstrumentListResult:
    return InstrumentListResult(
        market_id=market_id,
        instruments=instruments,
        total=total,
        page=max(1, page),
        per_page=per_page,
    )
