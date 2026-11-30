"""Re-export Caladata Folio parsers for the Atlass Portfolios white-label."""

from app.connectors.caladata_folio.parser import (
    accounts_from_settings,
    cash_from_dashboard,
    dec,
    deposit_instructions_from_settings,
    holdings_from_pf_summary,
    holdings_from_portfolio_rows,
    instruments_from_mde,
    markets_from_exchange_select,
    parse_settings_from_wa_html,
    summary_from_dashboard,
)

__all__ = [
    "accounts_from_settings",
    "cash_from_dashboard",
    "dec",
    "deposit_instructions_from_settings",
    "holdings_from_pf_summary",
    "holdings_from_portfolio_rows",
    "instruments_from_mde",
    "markets_from_exchange_select",
    "parse_settings_from_wa_html",
    "summary_from_dashboard",
]
