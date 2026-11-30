#!/usr/bin/env python3
"""Download CSL portal chunks and extract auth/portfolio API strings."""

from __future__ import annotations

import re
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://csl.portal.prod.mywealthcare.io"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)

# From _buildManifest argument list + key pages
CHUNKS = [
    "/_next/static/chunks/pages/_app-1c023e5093adb296.js",
    "/_next/static/chunks/pages/auth/signin-6ef36dc209b03486.js",
    "/_next/static/chunks/pages/auth/signin/form-663a07b9b831defd.js",
    "/_next/static/chunks/pages/auth/signin/page-cbcf58a02b2dfbc8.js",
    "/_next/static/chunks/pages/auth/two-factor-78071642444e20a9.js",
    "/_next/static/chunks/pages/invest/overview-e3261398682c6c65.js",
    "/_next/static/chunks/pages/invest/accounts/accounts-e11b7799374669ca.js",
    "/_next/static/chunks/pages/invest/trading-328ef1817551236a.js",
    "/_next/static/chunks/pages/dashboard/dashboard-a5baa7ad24a7d092.js",
    "/_next/static/chunks/pages/invest/securities-86eec23b1290f9a2.js",
    "/_next/static/build-1795272511044/_buildManifest.js",
]


def strings_of_interest(text: str) -> list[str]:
    hits = set()
    for m in re.findall(r"""["']([A-Za-z0-9_./$-]{3,120})["']""", text):
        low = m.lower()
        if any(
            k in low
            for k in (
                "auth",
                "login",
                "signin",
                "password",
                "portfolio",
                "holding",
                "account",
                "balance",
                "order",
                "trade",
                "security",
                "securities",
                "wallet",
                "deposit",
                "cash",
                "position",
                "instrument",
                "market",
                "trpc",
                "nuban",
                "equity",
                "fund",
                "csrf",
                "session",
                "tenant",
            )
        ):
            hits.add(m)
    return sorted(hits)


def main() -> int:
    out_dir = ROOT / "logs" / "csl_js"
    out_dir.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": UA}
    with httpx.Client(headers=headers, follow_redirects=True, timeout=90.0) as c:
        # also pull manifest-referenced static chunks that look portfolio-related
        man = c.get(BASE + "/_next/static/build-1795272511044/_buildManifest.js")
        (out_dir / "_buildManifest.js").write_text(man.text, encoding="utf-8")
        extra = sorted(set(re.findall(r"static/chunks/[A-Za-z0-9_./\[\]$-]+\.js", man.text)))
        targets = list(CHUNKS)
        # prefer invest/dashboard/auth page chunks and a few shared ones named in those pages
        for rel in extra:
            if any(k in rel for k in ("invest", "dashboard", "auth/signin", "auth/two-factor", "profile/profile")):
                targets.append("/_next/" + rel)

        seen = set()
        for path in targets:
            if path in seen:
                continue
            seen.add(path)
            r = c.get(BASE + path)
            name = path.strip("/").replace("/", "_")[-90:]
            dest = out_dir / name
            dest.write_bytes(r.content)
            print(f"{r.status_code} {len(r.content):7d} {path}")
            if r.status_code != 200 or "javascript" not in (r.headers.get("content-type") or "") and not path.endswith(".js"):
                continue
            text = r.text
            hits = strings_of_interest(text)
            if hits:
                (out_dir / (name + ".strings.txt")).write_text("\n".join(hits), encoding="utf-8")
                print("  strings", len(hits))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
