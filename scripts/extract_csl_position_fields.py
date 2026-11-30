#!/usr/bin/env python3
"""Find field accesses on valuation positions and order payloads."""

from pathlib import Path
import re

root = Path("logs/csl_chunks")
needles = [
    ".positions",
    "endingValuation",
    "topHoldings",
    "cashBalance",
    "tradingAccountNo",
    "addOrder.useMutation",
    "virtualAccount",
    "accountNo",
    "quantityHeld",
    "marketValue",
    "secDesc",
]
out = []
for path in sorted(root.glob("*.js")):
    text = path.read_text(encoding="utf-8", errors="ignore")
    for needle in needles:
        i = text.find(needle)
        if i < 0:
            continue
        # collect a few
        start = 0
        n = 0
        while n < 2:
            i = text.find(needle, start)
            if i < 0:
                break
            window = text[max(0, i - 120) : i + 280]
            if any(k in window for k in ("valuation", "position", "order", "account", "holding", "secId", "quantity")):
                out.append(f"\n== {path.name} {needle} @{i} ==\n{window}\n")
            start = i + len(needle)
            n += 1

Path("logs/csl_position_fields.txt").write_text("".join(out), encoding="utf-8")
print("chars", sum(len(x) for x in out), "blocks", len(out))
