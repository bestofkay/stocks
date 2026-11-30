"""Pure parsers: InvestMountain ABP JSON -> normalized models."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.connectors.models import (
    DepositInstructions,
    InstrumentListResult,
    MarketInstrument,
    NormalizedAccount,
    NormalizedHolding,
    OrderResult,
    OrderSide,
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


def cscs_accounts_from_session(session: dict[str, Any]) -> list[str]:
    """Extract CSCS trading account numbers from GetCurrentLoginInformations."""
    result = session.get("result") if isinstance(session.get("result"), dict) else session
    if not isinstance(result, dict):
        return []
    user = result.get("user") if isinstance(result.get("user"), dict) else {}
    rows = user.get("userTradingAccounts") if isinstance(user.get("userTradingAccounts"), list) else []
    out: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        acct = str(row.get("cscsAccount") or "").strip()
        if acct and acct not in out:
            out.append(acct)
    return out


def user_display_name(session: dict[str, Any]) -> str | None:
    result = session.get("result") if isinstance(session.get("result"), dict) else session
    if not isinstance(result, dict):
        return None
    user = result.get("user") if isinstance(result.get("user"), dict) else {}
    name = " ".join(
        p for p in (str(user.get("name") or "").strip(), str(user.get("surname") or "").strip()) if p
    ).strip()
    return name or str(user.get("userName") or "").strip() or None


def accounts_from_trading(
    cscs_list: list[str],
    *,
    balances: dict[str, Decimal | None] | None = None,
    display_name: str | None = None,
) -> list[NormalizedAccount]:
    balances = balances or {}
    out: list[NormalizedAccount] = []
    for cscs in cscs_list:
        label = f"{display_name} / {cscs}" if display_name else f"CSCS {cscs}"
        out.append(
            NormalizedAccount(
                external_account_id=cscs,
                account_name=label,
                account_type="brokerage",
                currency="NGN",
                cash_balance=balances.get(cscs),
            )
        )
    return out


def cash_from_balance(payload: dict[str, Any] | None) -> Decimal | None:
    if not isinstance(payload, dict):
        return None
    result = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    if not isinstance(result, dict):
        return None
    # Prefer spendable balance; fall back to back-office cash.
    return to_decimal(result.get("balance")) or to_decimal(result.get("backOfficeBalance"))


def holdings_from_valuation(rows: list[Any] | None) -> list[NormalizedHolding]:
    if not isinstance(rows, list):
        return []
    out: list[NormalizedHolding] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("security") or "").strip().upper()
        if not symbol:
            continue
        qty = to_decimal(row.get("totalHolding"))
        avg = to_decimal(row.get("actualAvgCost"))
        price = to_decimal(row.get("currentPrice"))
        mv = to_decimal(row.get("totalPortfolioValue"))
        cost = to_decimal(row.get("totalCost"))
        if cost is None and qty is not None and avg is not None:
            cost = qty * avg
        if mv is None and qty is not None and price is not None:
            mv = qty * price
        pnl = to_decimal(row.get("profitLoss"))
        if pnl is None and mv is not None and cost is not None:
            pnl = mv - cost
        out.append(
            NormalizedHolding(
                symbol=symbol,
                security_name=symbol,
                asset_type="equity",
                quantity=qty,
                average_cost=avg,
                cost_basis=cost,
                current_price=price,
                market_value=mv,
                unrealized_pnl=pnl,
                currency="NGN",
                security_identifier=f"symbol:{symbol}:NGN",
            )
        )
    return out


def holdings_from_holding_rows(rows: list[Any] | None) -> list[NormalizedHolding]:
    if not isinstance(rows, list):
        return []
    out: list[NormalizedHolding] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("security") or "").strip().upper()
        if not symbol:
            continue
        qty = to_decimal(row.get("totalHolding"))
        out.append(
            NormalizedHolding(
                symbol=symbol,
                security_name=symbol,
                asset_type="equity",
                quantity=qty,
                currency="NGN",
                security_identifier=f"symbol:{symbol}:NGN",
            )
        )
    return out


def summary_from_valuation(
    rows: list[Any] | None,
    *,
    cash: Decimal | None = None,
) -> PortfolioSummary | None:
    holdings = holdings_from_valuation(rows)
    if not holdings and cash is None:
        return PortfolioSummary(
            total_market_value=Decimal("0"),
            total_cost_basis=Decimal("0"),
            cash_value=None,
            unrealized_pnl=Decimal("0"),
            currency="NGN",
            valuation_source="broker_supplied",
        )
    mv = sum((h.market_value or Decimal("0")) for h in holdings) if holdings else Decimal("0")
    cost = sum((h.cost_basis or Decimal("0")) for h in holdings) if holdings else Decimal("0")
    pnl = sum((h.unrealized_pnl or Decimal("0")) for h in holdings) if holdings else Decimal("0")
    return PortfolioSummary(
        total_market_value=mv,
        total_cost_basis=cost,
        cash_value=cash,
        unrealized_pnl=pnl,
        currency="NGN",
        valuation_source="broker_supplied",
    )


def deposit_fallback(
    *,
    provider_name: str,
    cscs_account: str | None,
    account_name: str | None,
) -> DepositInstructions:
    return DepositInstructions(
        bank_name=f"{provider_name} (manual funding — confirm bank details with the desk)",
        account_number=None,
        account_name=account_name,
        currency="NGN",
        provider_reference=cscs_account,
        raw={
            "source": "fallback_no_virtual_account",
            "cscs_account": cscs_account,
            "note": (
                "InvestMountain Tradebook exposes no VNUBAN API. "
                "Use your CSCS account as the transfer reference once the desk "
                "provides the funding bank account."
            ),
        },
    )


def instruments_from_securities(
    rows: list[dict[str, Any]],
    *,
    stats_by_id: dict[str, dict[str, Any]] | None = None,
    search: str | None = None,
    page: int = 1,
    per_page: int = 100,
    equity_only: bool = True,
) -> InstrumentListResult:
    stats_by_id = stats_by_id or {}
    q = (search or "").strip().upper()
    filtered: list[MarketInstrument] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        subtype = str(row.get("securitySubType") or "").strip().upper()
        if equity_only and subtype in {"DEBT", "INDX", "INDEX_FUT", "NON-INTEREST"}:
            continue
        symbol = str(row.get("securityID") or "").strip().upper()
        if not symbol:
            continue
        name = str(row.get("securityDesc") or row.get("symbol") or symbol).strip()
        if q and q not in symbol and q not in name.upper():
            continue
        stat = stats_by_id.get(symbol) or {}
        last = to_decimal(
            stat.get("lastTradedPrice")
            or stat.get("closePrice")
            or row.get("tradingReferencePrice")
        )
        filtered.append(
            MarketInstrument(
                symbol=symbol,
                name=name,
                market_id="NGX",
                currency="NGN",
                last_price=last,
                asset_type="equity" if subtype in {"EQTY", "EQUITY", "PREMIUM", "GROWTH"} else subtype.lower() or "equity",
                provider_instrument_id=str(row.get("id") or "") or None,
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


def find_security(rows: list[dict[str, Any]], symbol: str) -> dict[str, Any] | None:
    target = symbol.strip().upper()
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("securityID") or "").strip().upper() == target:
            return row
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("symbol") or "").strip().upper() == target:
            return row
    return None


def order_result_from_response(payload: dict[str, Any], *, side: OrderSide, symbol: str) -> OrderResult:
    result = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    if not isinstance(result, dict):
        result = {}
    order = result.get("order") if isinstance(result.get("order"), dict) else result
    if not isinstance(order, dict):
        order = {}
    status_raw = str(order.get("orderStatus") or "submitted").strip().lower()
    # FIX / Tradebook: P=pending new, 0/A/new = accepted/new
    if status_raw in {"", "new", "pending", "submitted", "0", "a", "p"}:
        status = "submitted"
    else:
        status = status_raw
    oid = str(order.get("orderID") or order.get("clOrdID") or order.get("id") or "") or None
    message = str(result.get("message") or "Order submitted via InvestMountain")
    return OrderResult(
        external_order_id=oid,
        status=status,
        side=side,
        symbol=symbol.upper(),
        filled_qty=to_decimal(order.get("cumQty")),
        message=message,
        raw=payload if isinstance(payload, dict) else {"resp": payload},
    )
