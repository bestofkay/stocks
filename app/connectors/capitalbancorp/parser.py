"""Parsers for Capital Bancorp TradePal dashboard text / captured JSON."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from app.connectors.models import NormalizedAccount, NormalizedHolding, PortfolioSummary


_MONEY_RE = re.compile(r"₦\s*([0-9][0-9,]*(?:\.[0-9]+)?)")


def to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip().replace(",", "").replace("₦", "")
    if not text or text in {"-", "—", "N/A", "null"}:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def login_error_from_text(text: str) -> str | None:
    if not text:
        return None
    m = re.search(r"Authentication Failed[:\s]*([^\n\r]+)", text, flags=re.I)
    if m:
        return m.group(0).strip()
    if re.search(r"invalid user/password", text, flags=re.I):
        return "Authentication Failed: Invalid User/Password Credentials"
    return None


def welcome_name(text: str) -> str | None:
    m = re.search(r"Welcome,\s*([^\n\r!]+)\s*!", text, flags=re.I)
    if not m:
        m = re.search(r"Welcome\s+([^\n\r!]+)\s*!", text, flags=re.I)
    if not m:
        return None
    return m.group(1).strip(" ,") or None


def _labeled_money(text: str, label: str) -> Decimal | None:
    # Prefer value on the next line(s) after the label (dashboard card layout).
    m = re.search(
        rf"{re.escape(label)}\s*(?:\n|\r\n?|\s)+₦\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
        text,
        flags=re.I,
    )
    if m:
        return to_decimal(m.group(1))
    m = re.search(rf"{re.escape(label)}[^\n\r₦]*₦\s*([0-9][0-9,]*(?:\.[0-9]+)?)", text, flags=re.I)
    if m:
        return to_decimal(m.group(1))
    return None


def cash_from_dashboard(text: str) -> Decimal | None:
    for label in (
        "Balance Available for Purchases",
        "Your Balance Details",
        "Available Balance",
        "Cash Balance",
    ):
        val = _labeled_money(text, label)
        if val is not None:
            return val
    # Fallback: first naira amount near "Balance"
    m = re.search(r"Balance[^\n\r]{0,40}₦\s*([0-9][0-9,]*(?:\.[0-9]+)?)", text, flags=re.I)
    if m:
        return to_decimal(m.group(1))
    return None


def summary_from_dashboard(text: str, *, cash: Decimal | None = None) -> PortfolioSummary:
    mv = _labeled_money(text, "Total Market Value")
    cost = _labeled_money(text, "Total Cost")
    pnl = _labeled_money(text, "Total Gain/Loss")
    if cash is None:
        cash = cash_from_dashboard(text)
    if pnl is None and mv is not None and cost is not None:
        pnl = mv - cost
    return PortfolioSummary(
        total_market_value=mv,
        total_cost_basis=cost,
        cash_value=cash,
        unrealized_pnl=pnl,
        currency="NGN",
        valuation_source="broker_supplied",
    )


def holdings_from_dashboard(text: str) -> list[NormalizedHolding]:
    """Parse the Portfolio Holding table when stocks are present.

    Observed headers: Symbol, Quantity, Market Value, % Chg
    Empty state: ``Portfolio Holding (Displaying 0 stocks)``.
    """
    m = re.search(r"Portfolio Holding\s*\(Displaying\s*(\d+)\s*stocks?\)", text, flags=re.I)
    if m and int(m.group(1)) == 0:
        return []

    # Slice from holdings header to totals / analyze button.
    block_m = re.search(
        r"Portfolio Holding[^\n\r]*\n(.*?)(?:Total Market Value|Analyze My Portfolio|Portfolio Summary)",
        text,
        flags=re.I | re.S,
    )
    if not block_m:
        return []
    block = block_m.group(1)
    out: list[NormalizedHolding] = []
    # Rows like: SYMBOL <qty> ₦value <chg>
    for row in re.finditer(
        r"(?m)^([A-Z][A-Z0-9.]{1,15})\s+([0-9][0-9,]*(?:\.[0-9]+)?)\s+₦\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
        block,
    ):
        symbol = row.group(1).upper()
        if symbol in {"SYMBOL", "TOTAL", "SECTOR"}:
            continue
        qty = to_decimal(row.group(2))
        mv = to_decimal(row.group(3))
        price = (mv / qty) if mv is not None and qty not in (None, Decimal("0")) else None
        out.append(
            NormalizedHolding(
                symbol=symbol,
                security_name=symbol,
                asset_type="equity",
                quantity=qty,
                current_price=price,
                market_value=mv,
                currency="NGN",
                security_identifier=f"symbol:{symbol}:NGN",
            )
        )
    return out


def accounts_from_dashboard(
    text: str,
    *,
    user_id: str | None = None,
) -> list[NormalizedAccount]:
    name = welcome_name(text) or "Capital Bancorp"
    cash = cash_from_dashboard(text)
    ext = str(user_id or "primary").strip() or "primary"
    return [
        NormalizedAccount(
            external_account_id=ext,
            account_name=name,
            account_type="brokerage",
            currency="NGN",
            cash_balance=cash,
        )
    ]


def accounts_from_capture(payload: dict[str, Any] | None, *, fallback_name: str = "Capital Bancorp") -> list[NormalizedAccount]:
    if not isinstance(payload, dict):
        return [
            NormalizedAccount(
                external_account_id="primary",
                account_name=fallback_name,
                account_type="brokerage",
                currency="NGN",
            )
        ]
    rows = payload.get("accounts") if isinstance(payload.get("accounts"), list) else [payload]
    out: list[NormalizedAccount] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        ext = str(row.get("id") or row.get("account_id") or row.get("cust_aid") or "primary")
        name = str(row.get("name") or row.get("account_name") or fallback_name)
        out.append(
            NormalizedAccount(
                external_account_id=ext,
                account_name=name,
                account_type="brokerage",
                currency=str(row.get("currency") or "NGN"),
                cash_balance=to_decimal(row.get("cash") or row.get("cash_balance")),
            )
        )
    return out or [
        NormalizedAccount(
            external_account_id="primary",
            account_name=fallback_name,
            account_type="brokerage",
            currency="NGN",
        )
    ]


def holdings_from_capture(payload: Any) -> list[NormalizedHolding]:
    rows = payload
    if isinstance(payload, dict):
        rows = payload.get("holdings") or payload.get("positions") or []
    if not isinstance(rows, list):
        return []
    out: list[NormalizedHolding] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol") or row.get("security") or "").strip().upper()
        if not symbol:
            continue
        qty = to_decimal(row.get("quantity") or row.get("units") or row.get("qty"))
        price = to_decimal(row.get("price") or row.get("market_price") or row.get("last_price"))
        mv = to_decimal(row.get("market_value") or row.get("value"))
        avg = to_decimal(row.get("average_cost") or row.get("avg_price") or row.get("cost"))
        out.append(
            NormalizedHolding(
                symbol=symbol,
                security_name=str(row.get("name") or symbol),
                asset_type="equity",
                quantity=qty,
                average_cost=avg,
                current_price=price,
                market_value=mv,
                currency="NGN",
                security_identifier=f"symbol:{symbol}:NGN",
            )
        )
    return out


def summary_from_capture(payload: dict[str, Any] | None, *, cash: Decimal | None = None) -> PortfolioSummary | None:
    if not isinstance(payload, dict):
        return PortfolioSummary(cash_value=cash, currency="NGN", valuation_source="broker_supplied")
    mv = to_decimal(payload.get("total_market_value") or payload.get("market_value"))
    cost = to_decimal(payload.get("total_cost_basis") or payload.get("cost_basis"))
    if cash is None:
        cash = to_decimal(payload.get("cash") or payload.get("cash_value"))
    return PortfolioSummary(
        total_market_value=mv,
        total_cost_basis=cost,
        cash_value=cash,
        unrealized_pnl=(mv - cost) if mv is not None and cost is not None else None,
        currency="NGN",
        valuation_source="broker_supplied",
    )
