"""Probe InvestMountain dash/order endpoints with correct CSCS params."""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
from _creds import prompt_credentials  # noqa: E402

API = "https://investmountain.com:21021"
USER, PASS = prompt_credentials("IM")
CSCS = os.environ.get("IM_CSCS", "138059407")
OUT = Path("logs/investmountain_api_probe2.json")


def trunc(obj, n=500):
    s = json.dumps(obj, default=str)
    return s if len(s) <= n else s[:n] + "…"


def main() -> None:
    results: dict = {}
    with httpx.Client(timeout=60.0, verify=True, follow_redirects=True) as c:
        # config
        cfg = c.get(f"{API}/Home/Configuration")
        results["config"] = {"status": cfg.status_code, "body": cfg.text[:300]}

        auth = c.post(
            f"{API}/api/TokenAuth/Authenticate",
            json={
                "userNameOrEmailAddress": USER,
                "password": PASS,
                "rememberClient": True,
            },
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        body = auth.json()
        token = (body.get("result") or {}).get("accessToken")
        results["auth"] = {
            "status": auth.status_code,
            "success": body.get("success"),
            "userId": (body.get("result") or {}).get("userId"),
            "expireInSeconds": (body.get("result") or {}).get("expireInSeconds"),
        }
        if not token:
            OUT.write_text(json.dumps(results, indent=2), encoding="utf-8")
            print("auth failed", trunc(body))
            return

        h = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            ".AspNetCore.Culture": "c=en|uic=en",
            "Abp.TenantId": "1",
        }

        # session
        sess = c.get(f"{API}/api/services/app/Session/GetCurrentLoginInformations", headers=h)
        sess_j = sess.json()
        results["session"] = sess_j
        print("session", trunc(sess_j, 800))

        # user config
        uc = c.get(f"{API}/AbpUserConfiguration/GetAll", headers=h)
        results["user_config_keys"] = list((uc.json().get("result") or {}).keys())

        # balance / holdings / valuation with correct param names
        probes = [
            ("GET", f"/api/services/app/Order/GetDashAccountBalance", {"cscsAccount": CSCS}),
            ("GET", f"/api/services/app/BackOffice/GetDashAccountPortfolioHolding", {"cscsAcct": CSCS}),
            ("GET", f"/api/services/app/BackOffice/GetDashAccountPortfolioValuation", {"cscsAcct": CSCS}),
            ("GET", f"/api/services/app/Order/getStockOrders", None),
            ("GET", f"/api/services/app/order/getOrderTransactionSummary", {"cscsAccount": CSCS}),
            ("GET", f"/api/services/app/order/getOrderTransactionSummary", {"cscsAcct": CSCS}),
            ("GET", f"/api/services/app/order/getOrderTransactionSummary", {"account": CSCS}),
            ("GET", f"/api/services/app/BackOffice/GetCustomers", {"query": "JOHN"}),
            ("GET", f"/api/services/app/BackOffice/GetCustomers", {"query": CSCS}),
            ("GET", f"/api/services/app/MarketData/getSecurityLists", None),
            ("GET", f"/api/services/app/MarketData/GetMarketStats", None),
            ("GET", f"/api/services/app/MarketData/getPricelimitRange/", {"security": "GTCO"}),
        ]

        # also try alternate account field names from session
        for path, params in [
            ("/api/services/app/Order/GetDashAccountBalance", {"cscsAccount": CSCS}),
            ("/api/services/app/Order/GetDashAccountBalance", {"CscsAccount": CSCS}),
            ("/api/services/app/Order/GetDashAccountBalance", {"accountNumber": CSCS}),
        ]:
            r = c.get(f"{API}{path}", params=params, headers=h)
            key = f"GET {path} {params}"
            try:
                j = r.json()
            except Exception:
                j = {"_text": r.text[:400]}
            results[key] = {"status": r.status_code, "body": j}
            print(key, r.status_code, trunc(j, 400))

        for method, path, params in probes:
            if method == "GET":
                r = c.get(f"{API}{path}", params=params or {}, headers=h)
            else:
                r = c.post(f"{API}{path}", json=params or {}, headers=h)
            key = f"{method} {path} {params}"
            try:
                j = r.json()
            except Exception:
                j = {"_text": r.text[:400]}
            results[key] = {"status": r.status_code, "body": j}
            print(key, r.status_code, trunc(j, 350))

        # discover more services via swagger if present
        for swagger in ["/swagger/v1/swagger.json", "/swagger/docs/v1", "/swagger/index.html"]:
            r = c.get(f"{API}{swagger}", headers={"Accept": "application/json"})
            results[f"swagger {swagger}"] = {
                "status": r.status_code,
                "ctype": r.headers.get("content-type"),
                "len": len(r.content),
            }
            print("swagger", swagger, r.status_code, r.headers.get("content-type"), len(r.content))
            if r.status_code == 200 and "json" in (r.headers.get("content-type") or ""):
                try:
                    sw = r.json()
                    paths = list((sw.get("paths") or {}).keys())
                    results["swagger_paths"] = paths
                    print("swagger paths count", len(paths))
                    for p in paths:
                        if any(
                            x in p.lower()
                            for x in (
                                "balance",
                                "portfolio",
                                "order",
                                "account",
                                "bank",
                                "virtual",
                                "deposit",
                                "fund",
                                "customer",
                                "wallet",
                            )
                        ):
                            print(" ", p)
                except Exception as e:
                    print("swagger parse err", e)

    OUT.write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    print("wrote", OUT.resolve())


if __name__ == "__main__":
    main()
