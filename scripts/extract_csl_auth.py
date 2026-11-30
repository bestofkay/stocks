#!/usr/bin/env python3
"""Pull auth and tRPC client setup snippets from CSL bundles."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def windows(path: Path, needles: list[str], radius: int = 500) -> str:
    text = path.read_text(encoding="utf-8", errors="ignore")
    parts = [f"FILE {path.name} len={len(text)}\n"]
    for needle in needles:
        start = 0
        n = 0
        while n < 4:
            i = text.find(needle, start)
            if i < 0:
                break
            parts.append(f"\n--- {needle} @{i} ---\n")
            parts.append(text[max(0, i - radius) : i + radius])
            parts.append("\n")
            start = i + len(needle)
            n += 1
    return "".join(parts)


def main() -> int:
    app = ROOT / "logs" / "csl_js" / "_next_static_chunks_pages__app-1c023e5093adb296.js"
    signin = ROOT / "logs" / "csl_chunks" / "static_chunks_4523-7c45fee2817d0253.js"
    out = ROOT / "logs" / "csl_auth_snippets.txt"
    body = windows(
        app,
        ["httpBatchLink", "superjson", "trpc-batch", "/api/trpc", "clientId", "httpLink", "transformer"],
        700,
    )
    if signin.exists():
        body += "\n\n" + windows(
            signin,
            ["signIn", "twoFactor", "username", "csrf"],
            800,
        )
    out.write_text(body, encoding="utf-8")
    print("wrote", out, out.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
