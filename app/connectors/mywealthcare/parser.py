"""Normalize MyWealthCare tRPC payloads into connector models."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from app.connectors.models import (
    DepositInstructions,
    InstrumentListResult,
    MarketInfo,
    MarketInstrument,
    NormalizedAccount,
    NormalizedHolding,
    NormalizedTransaction,
    OrderResult,
    OrderSide,
    PortfolioSummary,
)


def _dec(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def accounts_from_list(rows: list[dict[str, Any]], *, provider_name: str) -> list[NormalizedAccount]:
    out: list[NormalizedAccount] = []
    for row in rows or []:
        acct_id = str(row.get("id") or row.get("accountId") or "")
        if not acct_id:
            continue
        label = row.get("accountLabel") or row.get("accountNo") or acct_id
        out.append(
            NormalizedAccount(
                external_account_id=acct_id,
                account_name=f"{provider_name} {label}",
                account_type="brokerage",
                currency=row.get("currency") or "NGN",
                cash_balance=_dec(row.get("cashBalance")),
            )
        )
    return out


def holdings_from_valuation(report: dict[str, Any], *, account_id: str | None = None) -> list[NormalizedHolding]:
    out: list[NormalizedHolding] = []
    for inv in report.get("investmentAccounts") or []:
        if account_id and str(inv.get("accountId") or "") != account_id:
            continue
        for pos in inv.get("positions") or []:
            qty = _dec(pos.get("quantity"))
            if qty is None or qty == 0:
                continue
            symbol = str(pos.get("secId") or "").strip().upper()
            name = str(pos.get("secDesc") or symbol or "Unknown").strip()
            out.append(
                NormalizedHolding(
                    symbol=symbol or None,
                    security_name=name,
                    security_identifier=f"symbol:{symbol}:NGN" if symbol else None,
                    asset_type=(pos.get("instrumentType") or "equity").lower(),
                    quantity=qty,
                    average_cost=_dec(pos.get("avgCost")),
                    cost_basis=_dec(pos.get("positionCost")),
                    current_price=_dec(pos.get("price")),
                    market_value=_dec(pos.get("positionValue") or pos.get("reportValue")),
                    unrealized_pnl=_dec(pos.get("gain")),
                    currency=pos.get("currency") or "NGN",
                )
            )
    return out


def summary_from_valuation(report: dict[str, Any], *, cash: Decimal | None = None) -> PortfolioSummary:
    return PortfolioSummary(
        total_market_value=_dec(report.get("currentAccountValue") or report.get("totalPositionBalance")),
        total_cost_basis=_dec(report.get("totalPositionCost")),
        cash_value=cash if cash is not None else _dec(report.get("totalCashBalance")),
        unrealized_pnl=None,
        currency=report.get("currency") or "NGN",
        valuation_source="broker_supplied",
    )


def cash_txns_from_page(page: dict[str, Any]) -> list[NormalizedTransaction]:
    out: list[NormalizedTransaction] = []
    for row in page.get("content") or []:
        amount = _dec(row.get("amount"))
        if amount is None:
            continue
        typ = str(row.get("type") or "").upper()
        if typ in {"WITHDRAWAL", "DEBIT", "FEE"} and amount > 0:
            amount = -amount
        out.append(
            NormalizedTransaction(
                external_transaction_id=str(row.get("id") or row.get("transNo") or ""),
                transaction_type=typ.lower() or "cash",
                total_amount=amount,
                currency=row.get("currency") or "NGN",
                transaction_date=_parse_date(row.get("transDate") or row.get("valueDate")),
            )
        )
    return out


def markets_from_list(payload: dict[str, Any] | list[Any]) -> list[MarketInfo]:
    rows = payload.get("content") if isinstance(payload, dict) else payload
    out: list[MarketInfo] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        code = str(row.get("marketCode") or row.get("code") or "").upper()
        if not code:
            continue
        out.append(
            MarketInfo(
                market_id=code,
                name=row.get("marketName") or row.get("label") or code,
                currency=row.get("currency") or "NGN",
            )
        )
    return out or [MarketInfo(market_id="NGX", name="Nigerian Exchange (NGX)", currency="NGN")]


def instruments_from_equity_page(
    page: dict[str, Any],
    *,
    market_id: str,
    search: str | None,
    page_no: int,
    per_page: int,
) -> InstrumentListResult:
    rows = list(page.get("content") or [])
    if search:
        q = search.strip().upper()
        rows = [
            r
            for r in rows
            if q in str(r.get("secId") or "").upper() or q in str(r.get("secDesc") or "").upper()
        ]
    total = len(rows)
    start = max(0, (page_no - 1) * per_page)
    chunk = rows[start : start + per_page]
    instruments = [
        MarketInstrument(
            symbol=str(r.get("secId") or "").upper(),
            name=r.get("secDesc"),
            market_id=str(r.get("marketCode") or market_id).upper(),
            currency=r.get("currency") or "NGN",
            last_price=_dec(r.get("price")),
            asset_type=(r.get("type") or "equity").lower(),
            provider_instrument_id=str(r.get("id") or "") or None,
        )
        for r in chunk
        if r.get("secId")
    ]
    return InstrumentListResult(
        market_id=market_id,
        page=page_no,
        per_page=per_page,
        total=total,
        instruments=instruments,
    )


def deposit_from_account(account: dict[str, Any], *, client_code: str | None = None) -> DepositInstructions | None:
    va = (account.get("virtualAccountNo") or "").strip()
    bank = (account.get("virtualAccountBankName") or "").strip()
    if not va:
        return None
    return DepositInstructions(
        bank_name=bank or None,
        account_number=va,
        account_name=account.get("accountLabel") or account.get("clientLabel"),
        currency=account.get("currency") or "NGN",
        provider_reference=client_code or account.get("tradingAccountNo") or account.get("accountNo"),
        raw={"source": "invest_account_virtual_account"},
    )


def deposit_fallback(
    *,
    provider_name: str,
    trading_account_no: str | None,
    client_code: str | None,
    account_name: str | None,
) -> DepositInstructions:
    ref = trading_account_no or client_code
    return DepositInstructions(
        bank_name=f"{provider_name} (manual funding — confirm bank details with the desk)",
        account_number=None,
        account_name=account_name,
        currency="NGN",
        provider_reference=ref,
        raw={
            "source": "fallback_no_virtual_account",
            "trading_account_no": trading_account_no,
            "client_code": client_code,
            "note": "Use your trading account / client code as transfer reference once the desk provides the funding bank account.",
        },
    )


def order_result_from_payload(payload: dict[str, Any], *, side: str, symbol: str) -> OrderResult:
    status = str(payload.get("orderStatus") or payload.get("status") or "submitted").lower()
    return OrderResult(
        external_order_id=str(payload.get("id") or payload.get("orderNo") or "") or None,
        status="submitted" if status in {"pending", "submitted", "open", "new"} else status,
        side=OrderSide.BUY if side.upper() == "BUY" else OrderSide.SELL,
        symbol=symbol.upper(),
        filled_qty=_dec(payload.get("filledQty")),
        message=payload.get("orderDesc") or payload.get("routingMessage") or "Order submitted",
        raw=payload,
    )


def _parse_date(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value)
    try:
        if "T" in text:
            return datetime.fromisoformat(text.replace("Z", "+00:00"))
        return datetime.strptime(text[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
