"""Pure parsers: Meritrade JSON -> normalized models."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.connectors.models import (
    DepositInstructions,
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
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip().replace(",", "").replace("₦", "")
    if not text or text in {"-", "—", "N/A", "null", ""}:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _money_amount(obj: Any) -> Decimal | None:
    if isinstance(obj, dict):
        return to_decimal(obj.get("amount"))
    return to_decimal(obj)


def accounts_from_portfolio(
    rows: list[dict[str, Any]],
    *,
    balances: dict[str, Decimal | None] | None = None,
) -> list[NormalizedAccount]:
    balances = balances or {}
    out: list[NormalizedAccount] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        pid = row.get("portfolio_id")
        if pid is None:
            continue
        ext = str(pid)
        name = str(row.get("customer_name") or row.get("portfolio_number") or f"Portfolio {pid}").strip()
        ptype = str(row.get("portfolio_type") or "brokerage").strip()
        cash = balances.get(ext)
        if cash is None:
            cash = _money_amount(row.get("available_cash"))
        label = name
        if ptype and ptype not in name:
            label = f"{name} ({ptype})"
        out.append(
            NormalizedAccount(
                external_account_id=ext,
                account_name=label,
                account_type="brokerage",
                currency="NGN",
                cash_balance=cash,
            )
        )
    return out


def holdings_from_rows(rows: list[dict[str, Any]] | None) -> list[NormalizedHolding]:
    if not isinstance(rows, list):
        return []
    out: list[NormalizedHolding] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("security_name") or row.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        qty = to_decimal(row.get("quantity_held") or row.get("quantity"))
        avg = to_decimal(row.get("cost_basis") or row.get("average_price"))
        price = to_decimal(row.get("market_price") or row.get("current_price") or row.get("last_price"))
        mv = to_decimal(row.get("valuation") or row.get("market_value"))
        if mv is None and qty is not None and price is not None:
            mv = qty * price
        cost = (qty * avg) if qty is not None and avg is not None else None
        pnl = to_decimal(row.get("gain") or row.get("unrealized_pnl"))
        if pnl is None and mv is not None and cost is not None:
            pnl = mv - cost
        out.append(
            NormalizedHolding(
                symbol=symbol,
                security_name=str(row.get("company_name") or row.get("name") or symbol).strip() or symbol,
                asset_type="equity",
                quantity=qty,
                average_cost=avg,
                cost_basis=cost,
                current_price=price,
                market_value=mv,
                unrealized_pnl=pnl,
                currency=str(row.get("currency") or "NGN"),
                security_identifier=f"symbol:{symbol}:NGN",
            )
        )
    return out


def summary_from_portfolio_row(
    row: dict[str, Any] | None,
    *,
    cash: Decimal | None = None,
) -> PortfolioSummary | None:
    if not isinstance(row, dict):
        return None
    mv = _money_amount(row.get("current_valuation"))
    cost = _money_amount(row.get("cost_basis"))
    if cash is None:
        cash = _money_amount(row.get("available_cash"))
    return PortfolioSummary(
        total_market_value=mv,
        total_cost_basis=cost,
        cash_value=cash,
        unrealized_pnl=(mv - cost) if mv is not None and cost is not None else None,
        currency="NGN",
        valuation_source="broker_supplied",
    )


def deposit_from_wallet(payload: dict[str, Any]) -> DepositInstructions:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not isinstance(data, dict):
        raise ValueError("wallet account payload missing")
    number = str(data.get("account_number") or "").strip()
    bank = str(data.get("bank_name") or "Meritrade").strip()
    name = str(data.get("account_name") or "").strip() or None
    if not number:
        raise ValueError("account_number missing")
    return DepositInstructions(
        bank_name=bank,
        account_number=number,
        account_name=name,
        currency="NGN",
        provider_reference=number,
        raw={"funding_method": "vnuban", "wallet": data},
    )


def instruments_from_securities(
    rows: list[dict[str, Any]],
    *,
    search: str | None = None,
    page: int = 1,
    per_page: int = 100,
) -> InstrumentListResult:
    q = (search or "").strip().upper()
    filtered: list[MarketInstrument] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        name = str(row.get("companyName") or row.get("company_name") or symbol).strip()
        if q and q not in symbol and q not in name.upper():
            continue
        filtered.append(
            MarketInstrument(
                symbol=symbol,
                name=name,
                market_id="NGX",
                currency=str(row.get("currency") or "NGN"),
                last_price=to_decimal(row.get("currentValue") or row.get("current_price")),
                asset_type="equity",
                provider_instrument_id=str(row.get("id") or row.get("zanibal_id") or "") or None,
            )
        )
    page = max(1, page)
    per_page = max(1, min(per_page, 500))
    start = (page - 1) * per_page
    end = start + per_page
    return InstrumentListResult(
        market_id="NGX",
        instruments=filtered[start:end],
        total=len(filtered),
        page=page,
        per_page=per_page,
    )
