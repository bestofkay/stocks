"""Pure parsers: Coronation Wealth decrypted JSON -> normalized models."""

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

EQUITIES_ACCOUNT_ID = "equities"
FUNDS_ACCOUNT_ID = "funds"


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


def accounts_from_profile(
    profile: dict[str, Any],
    *,
    equities_balance: dict[str, Any] | None = None,
) -> list[NormalizedAccount]:
    user = (profile.get("user") if isinstance(profile, dict) else None) or {}
    name = str(user.get("name") or "").strip()
    if not name:
        first = str(user.get("first_name") or "").strip()
        last = str(user.get("last_name") or "").strip()
        name = f"{first} {last}".strip() or "Coronation account"
    mongo_id = str(profile.get("mongo_id") or user.get("id") or "primary")
    cash = None
    if isinstance(equities_balance, dict):
        wallet = (equities_balance.get("Data") or {}).get("wallet") or {}
        cash = to_decimal(wallet.get("available_balance"))
        if cash is None:
            cash = to_decimal(wallet.get("current_balance"))
    return [
        NormalizedAccount(
            external_account_id=f"{EQUITIES_ACCOUNT_ID}:{mongo_id}",
            account_name=f"{name} (Equities)",
            account_type="brokerage",
            currency="NGN",
            cash_balance=cash,
        ),
        NormalizedAccount(
            external_account_id=f"{FUNDS_ACCOUNT_ID}:{mongo_id}",
            account_name=f"{name} (Funds)",
            account_type="investment",
            currency="NGN",
            cash_balance=None,
        ),
    ]


def holdings_from_portfolio_full(payload: dict[str, Any], *, account_kind: str) -> list[NormalizedHolding]:
    data = payload.get("Data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return []
    out: list[NormalizedHolding] = []
    if account_kind == EQUITIES_ACCOUNT_ID:
        for row in data.get("userStocks") or []:
            if not isinstance(row, dict):
                continue
            symbol = str(row.get("symbol") or "").strip().upper()
            if not symbol:
                continue
            qty = to_decimal(row.get("restQuantity"))
            price = to_decimal(row.get("currentPrice"))
            avg = to_decimal(row.get("buyPrice"))
            mv = to_decimal(row.get("currentValue"))
            cost = to_decimal(row.get("startValue"))
            pnl = to_decimal(row.get("valueChange"))
            out.append(
                NormalizedHolding(
                    symbol=symbol,
                    security_name=str(row.get("name") or symbol).strip() or symbol,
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
    elif account_kind == FUNDS_ACCOUNT_ID:
        for row in data.get("userFunds") or []:
            if not isinstance(row, dict):
                continue
            code = str(row.get("productCode") or row.get("symbol") or "").strip()
            name = str(row.get("productName") or row.get("name") or code).strip() or "Fund"
            units = to_decimal(row.get("units") or row.get("quantity") or row.get("restQuantity"))
            mv = to_decimal(row.get("currentValue") or row.get("marketValue") or row.get("amount"))
            out.append(
                NormalizedHolding(
                    symbol=code or name[:32],
                    security_name=name,
                    asset_type="fund",
                    quantity=units,
                    market_value=mv,
                    currency=str(row.get("currency") or "NGN"),
                    security_identifier=f"fund:{code or name}:NGN",
                )
            )
    return out


def cash_from_equities_balance(payload: dict[str, Any] | None) -> Decimal | None:
    if not isinstance(payload, dict):
        return None
    wallet = ((payload.get("Data") or {}) if isinstance(payload.get("Data"), dict) else {}).get("wallet") or {}
    return to_decimal(wallet.get("available_balance")) or to_decimal(wallet.get("current_balance"))


def summary_from_portfolio(
    full: dict[str, Any] | None,
    *,
    cash: Decimal | None = None,
    account_kind: str = EQUITIES_ACCOUNT_ID,
) -> PortfolioSummary | None:
    if not isinstance(full, dict):
        return None
    bal = full.get("balance") if isinstance(full.get("balance"), dict) else {}
    if account_kind == EQUITIES_ACCOUNT_ID:
        stocks = bal.get("stocks") if isinstance(bal.get("stocks"), dict) else {}
        mv = to_decimal(stocks.get("total_current_value"))
        cost = to_decimal(stocks.get("total_start_value"))
    else:
        funds = bal.get("funds") if isinstance(bal.get("funds"), dict) else {}
        mv = to_decimal(funds.get("NGN_total_current_value"))
        cost = None
    return PortfolioSummary(
        total_market_value=mv,
        total_cost_basis=cost,
        cash_value=cash if account_kind == EQUITIES_ACCOUNT_ID else None,
        unrealized_pnl=(mv - cost) if mv is not None and cost is not None else None,
        currency="NGN",
        valuation_source="broker_supplied",
    )


def deposit_from_bank_details(payload: dict[str, Any], *, account_name: str | None = None) -> DepositInstructions:
    inv = payload.get("investment_account") if isinstance(payload, dict) else None
    if not isinstance(inv, dict):
        # Some envelopes nest under data
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict):
            inv = data.get("investment_account") if isinstance(data.get("investment_account"), dict) else data
    if not isinstance(inv, dict):
        raise ValueError("investment_account missing")
    number = str(inv.get("AccountNumber") or inv.get("account_number") or "").strip()
    bank = str(inv.get("BankName") or inv.get("bank_name") or "Coronation").strip()
    name = str(inv.get("AccountName") or inv.get("account_name") or account_name or "").strip() or None
    if not number:
        raise ValueError("AccountNumber missing")
    return DepositInstructions(
        bank_name=bank,
        account_number=number,
        account_name=name,
        currency="NGN",
        provider_reference=number,
        raw={"funding_method": "vnuban", "investment_account": inv},
    )


def instruments_from_explore(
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
        if row.get("isHidden") is True:
            continue
        symbol = str(row.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        name = str(row.get("name") or symbol).strip()
        if q and q not in symbol and q not in name.upper():
            continue
        price = to_decimal(row.get("close") or row.get("averagePrice") or row.get("pClose"))
        filtered.append(
            MarketInstrument(
                symbol=symbol,
                name=name,
                market_id="NGX",
                currency=str(row.get("currency") or "NGN"),
                last_price=price,
                asset_type="equity",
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
