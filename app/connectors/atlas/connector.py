"""Atlass Portfolios Limited (CitiTrader) — Caladata Folio white-label.

Implementation status: OPERATIONAL (live-verified 2026-11-12)
-------------------------------------------------------------
Portal: https://app.atlassportfolios.com/customers/
Shared stack: app.connectors.caladata_folio
"""

from __future__ import annotations

from app.connectors.caladata_folio.base import CaladataFolioConnector
from app.connectors.models import ImplementationStatus
from app.connectors.registry import register_connector


@register_connector("atlas")
class AtlasConnector(CaladataFolioConnector):
    provider_id = "atlas"
    provider_name = "Atlass Portfolios Limited"
    origin = "https://app.atlassportfolios.com"
    approved_domains = frozenset({"app.atlassportfolios.com"})
    short_name = "Atlas"
    credential_description = "CitiTrader Login ID on app.atlassportfolios.com"
    portal_label = "app.atlassportfolios.com"
    funding_broker_name = "Atlass Portfolios"
    contact_email = "info@atlassportfolios.com"
    extra_blockers = [
        "Online card funding (WebPay) is disabled for this portal (canPayOnline=false).",
    ]
    implementation_status = ImplementationStatus.OPERATIONAL
