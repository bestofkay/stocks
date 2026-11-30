#!/usr/bin/env python3
"""Print short windows around key CSL procedure names."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHUNKS = ROOT / "logs" / "csl_chunks"
NEEDLES = [
    "getInvestmentAccounts",
    "getAccountsForClient",
    "getPortfolioPositionForSecurity",
    "getClientValuationStatementReport",
    "getClientCenterValuationReport",
    "getSubAccountBalance",
    "listEquityByMarketCode",
    "getMarketList",
    "addOrder",
    "validateOrder",
    "signIn(",
    "credentials",
    "csrfToken",
    "getExchangeOrdersValueSummary",
    "listAccountEquityOrders",
    "listAccountCashTransactions",
    "downloadValuationStatement",
    "getSubAccountStatement",
]


def main() -> int:
    out = ROOT / "logs" / "csl_contexts.txt"
    parts: list[str] = []
    for path in sorted(CHUNKS.glob("*.js")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for needle in NEEDLES:
            start = 0
            n = 0
            while n < 3:
                i = text.find(needle, start)
                if i < 0:
                    break
                window = text[max(0, i - 180) : i + 420]
                parts.append(f"\n===== {path.name} :: {needle} @ {i} =====\n{window}\n")
                start = i + len(needle)
                n += 1
    out.write_text("".join(parts), encoding="utf-8")
    print("wrote", out, "chars", out.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
