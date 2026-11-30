#!/usr/bin/env python3
"""Extract API/auth paths from InvestMountain JS bundles."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "logs" / "investmountain_api_paths.txt"


def main() -> int:
    hits: set[str] = set()
    for path in (ROOT / "logs").glob("im_*.js"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for m in re.findall(r"/api/[A-Za-z0-9_./\-]+", text):
            hits.add(m.rstrip("\"'"))
        for m in re.findall(r"services/app/[A-Za-z]+/[A-Za-z]+", text):
            hits.add("/api/" + m if not m.startswith("/api") else m)
        for m in re.findall(r"TokenAuth/[A-Za-z]+", text):
            hits.add("/api/" + m)
    interesting = [
        h
        for h in sorted(hits)
        if re.search(
            r"(auth|token|account|portfolio|hold|order|wallet|cash|deposit|balance|"
            r"user|securit|fund|market|nuban|position|client|session|login|Authenticate|"
            r"Profile|Customer|Virtual|Bank|Trade|Watch)",
            h,
            re.I,
        )
    ]
    OUT.write_text("\n".join(interesting) + "\n\nALL:\n" + "\n".join(sorted(hits)), encoding="utf-8")
    print("interesting", len(interesting), "all", len(hits), "wrote", OUT)
    for h in interesting:
        print(h)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
