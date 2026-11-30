"""SMADAC Securities Limited (SMATrade) — Caladata Folio white-label.

Implementation status: OPERATIONAL (live-verified 2026-11-23)
-------------------------------------------------------------
Portal: https://online.smadacsecuritiesltd.com/customers/
Same Folio login and cftrader WebSocket stack as Atlass Portfolios.
"""

from __future__ import annotations

from app.connectors.caladata_folio.base import CaladataFolioConnector
from app.connectors.models import ImplementationStatus
from app.connectors.registry import register_connector


@register_connector("smadac")
class SmadacConnector(CaladataFolioConnector):
    provider_id = "smadac"
    provider_name = "SMADAC Securities Limited"
    origin = "https://online.smadacsecuritiesltd.com"
    approved_domains = frozenset({"online.smadacsecuritiesltd.com"})
    short_name = "Smadac"
    credential_description = "SMATrade Login ID on online.smadacsecuritiesltd.com"
    portal_label = "online.smadacsecuritiesltd.com"
    funding_broker_name = "SMADAC Securities Limited"
    contact_email = ""
    extra_blockers = [
        "Online card funding (WebPay) is disabled for this portal (canPayOnline=false).",
        "Per-symbol portfolio grid and the market-data snapshot can be empty; holdings then use the dashboard asset-class summary.",
    ]
    implementation_status = ImplementationStatus.OPERATIONAL
