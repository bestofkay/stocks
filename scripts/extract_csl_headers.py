#!/usr/bin/env python3
from pathlib import Path

p = Path("logs/csl_js/_next_static_chunks_pages__app-1c023e5093adb296.js")
text = p.read_text(encoding="utf-8", errors="ignore")
i = text.find('"/api/trpc"')
print("idx", i)
print(text[i - 200 : i + 1800])
print("\n\n==== TENANT ====\n")
j = text.find("mw-tenant")
print("idx", j)
print(text[max(0, j - 400) : j + 800])
