#!/usr/bin/env python3
"""Find tRPC procedure names in CSL portal JS chunks."""

from __future__ import annotations

import re
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://csl.portal.prod.mywealthcare.io"
MANIFEST = "/_next/static/build-1795272511044/_buildManifest.js"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)

# Pages whose shared chunks are most likely to name portfolio procedures.
FOCUS = (
    "/invest/overview",
    "/invest/accounts/accounts",
    "/invest/trading",
    "/invest/trading/new-trade-order",
    "/dashboard/dashboard",
    "/auth/signin/page",
    "/auth/two-factor",
    "/profile/profile",
    "/invest/funds",
    "/invest/securities/[marketCode]/[secId]",
)


def main() -> int:
    out = ROOT / "logs" / "csl_procedures.txt"
    headers = {"User-Agent": UA}
    with httpx.Client(headers=headers, follow_redirects=True, timeout=90.0) as c:
        man = c.get(BASE + MANIFEST).text
        # manifest is a function call; grab page -> chunk lists by regex
        pages = re.findall(r'"(/[^"]+)":\[([^\]]*)\]', man)
        wanted: list[str] = []
        for page, body in pages:
            if page not in FOCUS and not page.startswith("/invest"):
                continue
            for rel in re.findall(r"static/chunks/[^\"']+\.js", body):
                wanted.append("/_next/" + rel)
        # also the argument chunks are referenced as variables; pull every static/chunks path
        # from the whole manifest for invest-related variable resolution is hard.
        # Download ALL unique chunk paths in the manifest — there are ~80, acceptable.
        all_chunks = sorted(set(re.findall(r"static/chunks/[A-Za-z0-9_./\[\]$-]+\.js", man)))
        print("chunks", len(all_chunks))
        hits: set[str] = set()
        proc_re = re.compile(
            r"(?:useQuery|useMutation|useInfiniteQuery)\(|"
            r"([A-Za-z][A-Za-z0-9_]{1,40}(?:\.[A-Za-z][A-Za-z0-9_]{1,40}){1,4})"
        )
        interesting = re.compile(
            r"(account|portfolio|holding|balance|order|trade|security|position|cash|"
            r"wallet|deposit|fund|market|instrument|session|auth|signin|user|equity|"
            r"nuban|statement|valuation|tenant)",
            re.I,
        )
        dest_dir = ROOT / "logs" / "csl_chunks"
        dest_dir.mkdir(parents=True, exist_ok=True)
        for i, rel in enumerate(all_chunks):
            url = BASE + "/_next/" + rel
            r = c.get(url)
            if r.status_code != 200:
                print("MISS", r.status_code, rel)
                continue
            text = r.text
            name = rel.replace("/", "_")[-100:]
            (dest_dir / name).write_bytes(r.content)
            # dotted identifiers that look like routers
            for m in re.findall(r"[A-Za-z_$][\w$]{1,40}(?:\.[A-Za-z_$][\w$]{1,40}){1,5}", text):
                if interesting.search(m) and not m.startswith("http") and "prototype" not in m:
                    if any(x in m.lower() for x in ("mui", "react", "webpack", "emotion", "next", "css")):
                        continue
                    hits.add(m)
            if (i + 1) % 20 == 0:
                print("progress", i + 1, "hits", len(hits))
        lines = sorted(hits)
        out.write_text("\n".join(lines), encoding="utf-8")
        print("wrote", len(lines), "to", out)
        for line in lines:
            if any(k in line.lower() for k in ("portfolio", "holding", "signin", "trpc", "balance", "position")):
                print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
