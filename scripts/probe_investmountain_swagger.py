"""Extract InvestMountain swagger schemas for Order/BackOffice/Account."""
from __future__ import annotations

import json
from pathlib import Path

import httpx

API = "https://investmountain.com:21021"
OUT = Path("logs/investmountain_swagger_relevant.json")


def main() -> None:
    with httpx.Client(timeout=60.0) as c:
        sw = c.get(f"{API}/swagger/v1/swagger.json").json()

    paths = sw.get("paths") or {}
    defs = sw.get("definitions") or sw.get("components", {}).get("schemas") or {}

    # dump all path summaries
    summary = {}
    for p, methods in paths.items():
        summary[p] = {
            m: {
                "operationId": meta.get("operationId"),
                "parameters": meta.get("parameters"),
                "consumes": meta.get("consumes"),
                "responses": list((meta.get("responses") or {}).keys()),
            }
            for m, meta in methods.items()
            if isinstance(meta, dict)
        }

    # pull definitions that look order-related
    interesting_defs = {}
    for name, schema in defs.items():
        low = name.lower()
        if any(
            x in low
            for x in (
                "order",
                "balance",
                "portfolio",
                "account",
                "customer",
                "market",
                "security",
                "trade",
                "bank",
                "wallet",
                "deposit",
                "fund",
            )
        ):
            interesting_defs[name] = schema

    # also dump full SendNewOrder path detail
    order_paths = {p: v for p, v in paths.items() if "Order" in p or "order" in p or "BackOffice" in p or "Customer" in p or "Account" in p}

    out = {
        "all_paths": list(paths.keys()),
        "order_related_paths": order_paths,
        "interesting_defs": interesting_defs,
        "def_names": sorted(defs.keys()),
    }
    OUT.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print("paths", len(paths))
    print("defs", len(defs))
    print("interesting defs", len(interesting_defs))
    for name in sorted(interesting_defs):
        props = (interesting_defs[name].get("properties") or {})
        print(f"  {name}: {list(props.keys())[:20]}")
    print("wrote", OUT.resolve())


if __name__ == "__main__":
    main()
