"""Probe InvestMountain order fee summary + security metadata for GTCO."""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
from _creds import prompt_credentials  # noqa: E402

API = "https://investmountain.com:21021"
USER, PASS = prompt_credentials("IM")
CSCS = os.environ.get("IM_CSCS", "138059407")
OUT = Path("logs/investmountain_order_probe.json")


def main() -> None:
    out: dict = {}
    with httpx.Client(timeout=60.0) as c:
        auth = c.post(
            f"{API}/api/TokenAuth/Authenticate",
            json={"userNameOrEmailAddress": USER, "password": PASS, "rememberClient": True},
        ).json()
        token = auth["result"]["accessToken"]
        h = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Abp.TenantId": "1",
        }

        # find GTCO in security list
        secs = c.get(f"{API}/api/services/app/MarketData/getSecurityLists", headers=h).json()
        items = (secs.get("result") or {}).get("items") or []
        gtco = [x for x in items if str(x.get("symbol") or "").upper() == "GTCO" or str(x.get("securityID") or "").upper() == "GTCO"]
        out["gtco"] = gtco[:3]
        print("gtco", json.dumps(gtco[:1], indent=2)[:800])

        # equity sample
        equities = [x for x in items if str(x.get("securitySubType") or "").upper() in {"EQTY", "EQUITY", "CS", "COMMON"} or str(x.get("securityType") or "") in {"CS", "EQTY"}]
        out["equity_sample"] = equities[:5]
        out["equity_count"] = len(equities)
        out["subtype_counts"] = {}
        for x in items:
            st = str(x.get("securitySubType") or "?")
            out["subtype_counts"][st] = out["subtype_counts"].get(st, 0) + 1
        print("subtypes", out["subtype_counts"])
        print("equity_count", len(equities))

        # market stats for GTCO
        stats = c.get(f"{API}/api/services/app/MarketData/GetMarketStats", headers=h).json()
        sitems = (stats.get("result") or {}).get("items") or []
        gtco_stats = [x for x in sitems if str(x.get("securityID") or "").upper() == "GTCO"]
        out["gtco_stats"] = gtco_stats[:2]
        print("gtco_stats", json.dumps(gtco_stats[:1], indent=2)[:600])

        # fee summary variants
        sec = (gtco[0] if gtco else equities[0]) if (gtco or equities) else None
        if sec:
            symbol = sec.get("securityID") or sec.get("symbol")
            for side in ("1", "2", "Buy", "Sell", "BUY", "SELL", "B", "S"):
                for otype in ("1", "2", "Market", "Limit", "MARKET", "LIMIT"):
                    params = {
                        "Security": symbol,
                        "Volume": 1,
                        "Side": side,
                        "OrderType": otype,
                        "Account": CSCS,
                        "Price": 0,
                    }
                    r = c.get(
                        f"{API}/api/services/app/Order/GetOrderTransactionSummary",
                        params=params,
                        headers=h,
                    )
                    try:
                        j = r.json()
                    except Exception:
                        j = {"_text": r.text[:200]}
                    key = f"summary side={side} type={otype}"
                    ok = r.status_code == 200 and j.get("success")
                    if ok or (side in ("1", "Buy", "BUY") and otype in ("1", "Market", "MARKET")):
                        out[key] = {"status": r.status_code, "body": j}
                        print(key, r.status_code, "success=", j.get("success"), "err=", (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else j.get("error"))
                        if ok:
                            print("  result", json.dumps(j.get("result"), default=str)[:400])
                            # stop after first success of each family
                            break
                else:
                    continue
                break

        # GetAllCustomers (may be admin-only)
        r = c.get(f"{API}/api/services/app/BackOffice/GetAllCustomers", headers=h)
        try:
            j = r.json()
        except Exception:
            j = {"_text": r.text[:300]}
        out["GetAllCustomers"] = {"status": r.status_code, "body": j if r.status_code != 200 else {"count": len(j.get("result") or []), "sample": (j.get("result") or [])[:2]}}
        print("GetAllCustomers", r.status_code, out["GetAllCustomers"]["body"] if r.status_code != 200 else f"count={(out['GetAllCustomers']['body'].get('count'))}")

        # User Get self
        sess = c.get(f"{API}/api/services/app/Session/GetCurrentLoginInformations", headers=h).json()
        uid = ((sess.get("result") or {}).get("user") or {}).get("id")
        r = c.get(f"{API}/api/services/app/User/Get", params={"Id": uid}, headers=h)
        try:
            j = r.json()
        except Exception:
            j = {"_text": r.text[:400]}
        out["User.Get"] = {"status": r.status_code, "body": j}
        print("User.Get", r.status_code, json.dumps(j, default=str)[:500])

    OUT.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print("wrote", OUT.resolve())


if __name__ == "__main__":
    main()
