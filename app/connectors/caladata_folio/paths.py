"""Path helpers for Caladata Folio / CitiTrader portals."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse


COMMON_BLOCKERS = [
    "No public API docs; endpoints observed from an authorized CitiTrader session.",
    "Portfolio/order detail grids use Caladata Folio WebSocket services (cftrader).",
    "Provider enforces single concurrent login; connector must logout to release the lock.",
    "OMS equity orders need an open FIX session (ftwsfes snlst on=true); exchange may still reject saves outside hours.",
]


@dataclass(frozen=True)
class FolioPaths:
    base: str
    approved_domains: frozenset[str]
    login_page: str
    auth_validate: str
    auth_login: str
    auth_override: str
    logout_user: str
    wa: str
    ws: str
    cookie_domain: str
    default_market: str = "NGX"


def build_paths(origin: str, *, extra_domains: frozenset[str] | None = None) -> FolioPaths:
    origin = origin.rstrip("/")
    host = (urlparse(origin).hostname or "").lower()
    domains = frozenset({host}) | (extra_domains or frozenset())
    return FolioPaths(
        base=origin,
        approved_domains=domains,
        login_page=f"{origin}/customers/",
        auth_validate=f"{origin}/folio/authCustomer?a=v",
        auth_login=f"{origin}/folio/authCustomer",
        auth_override=f"{origin}/folio/authCustomer?a=o",
        logout_user=f"{origin}/customers/logoutUser?e=ft",
        wa=f"{origin}/customers/wa/",
        ws=f"wss://{host}/cftrader",
        cookie_domain=host,
    )
