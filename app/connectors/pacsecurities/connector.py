"""PAC Securities Limited — MyWealthCare at pac-sec.portal.prod.mywealthcare.io.

Implementation status: OPERATIONAL (live-verified 2026-11-23)
-------------------------------------------------------------
NextAuth credentials + tRPC. Observed: investment accounts, valuation holdings,
cash transactions, NGX equity list, order validate/add, and optional VA deposits.
"""

from __future__ import annotations

from app.connectors.models import ImplementationStatus
from app.connectors.mywealthcare.base import MyWealthCareConnector
from app.connectors.registry import register_connector


@register_connector("pacsecurities")
class PacSecuritiesConnector(MyWealthCareConnector):
    provider_id = "pacsecurities"
    provider_name = "PAC Securities"
    origin = "https://pac-sec.portal.prod.mywealthcare.io"
    tenant_id = "pac-sec"
    approved_domains = frozenset({"pac-sec.portal.prod.mywealthcare.io", "portal.prod.mywealthcare.io"})
    username_label = "Username"
    implementation_status = ImplementationStatus.OPERATIONAL
    extra_blockers = [
        "This account's virtualAccountNo was empty at discovery; deposit instructions may be manual until a VA is issued.",
    ]
