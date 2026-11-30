"""First Securities Brokers connector — Zanibal E-Business Suite at myportfolio.first-securities.com/securities.

Implementation status: SCAFFOLDED. Portal matches WSTC/SISL (CustInfo / Trade / MarketStats).
Login AES-encrypts the password client-side; the CryptoJS ``enkey`` is embedded in the login
page and rotates per load, so the shared Zanibal base scrapes it from the same GET that yields
the anti-forgery token. Dashboard shows shared First Bank funding details (override deposits).
Flip to OPERATIONAL after ``scripts/record_iw_flow.py firstsecurities`` passes.
"""

from __future__ import annotations

import re

from app.connectors.models import (
    DataCapability,
    DepositInstructions,
    ImplementationStatus,
    ProviderMetadata,
)
from app.connectors.registry import register_connector
from app.connectors.zanibal_iw.base import COMMON_BLOCKERS, ZanibalIWConnector
from app.core.errors import AppError, ErrorCode


@register_connector("firstsecurities")
class FirstSecuritiesConnector(ZanibalIWConnector):
    provider_id = "firstsecurities"
    provider_name = "First Securities"
    origin = "https://myportfolio.first-securities.com"
    base_path = "/securities"
    approved_domains = frozenset({"myportfolio.first-securities.com"})
    # Non-None enables AES; empty string forces scraping ``var enkey`` from the login HTML.
    password_aes_key = ""
    username_label = "User Account ID / Customer Number"
    extra_blockers = [
        "Login AES enkey rotates per page load and is scraped from the login HTML.",
        "Deposit instructions use the shared First Bank funding account shown on the dashboard "
        "(reference = your 9-digit User Account ID).",
    ]
    implementation_status = ImplementationStatus.SCAFFOLDED

    @classmethod
    def metadata(cls) -> ProviderMetadata:
        meta = super().metadata()
        caps = list(meta.capabilities)
        if DataCapability.DEPOSIT_INSTRUCTIONS not in caps:
            caps.append(DataCapability.DEPOSIT_INSTRUCTIONS)
        blockers = [
            b
            for b in COMMON_BLOCKERS
            if "deposit instructions are not offered" not in b.lower()
        ] + list(cls.extra_blockers)
        notes = (
            f"Zanibal E-Business Suite portal at {cls.origin}{cls.base_path} (cookie session, HTML scraping). "
            "Equities, treasury bills/bonds, cash statement, portfolio transactions, market stats, "
            "equity buy/sell via Trade, and shared First Bank deposit instructions. Caveats: "
            + "; ".join(blockers)
        )
        return meta.model_copy(update={"capabilities": caps, "notes": notes})

    async def get_deposit_instructions(self) -> DepositInstructions:
        self._require_auth()
        # Funding copy appears on the home dashboard; Fund Account is /Default/Start.
        for path in ("", "/Default/Start"):
            resp, _page = await self._get_page(self.url(path))
            parsed = _deposit_from_text(resp.text)
            if parsed is not None:
                if not parsed.provider_reference and self._customer_no:
                    parsed = parsed.model_copy(update={"provider_reference": self._customer_no})
                return parsed
        raise AppError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            "First Securities funding details were not found on the dashboard",
            status_code=502,
        )


def _deposit_from_text(text: str) -> DepositInstructions | None:
    if not text:
        return None
    bank = _field(text, r"Bank\s*:\s*([^\n\r<]+)")
    number = _field(text, r"Account Number\s*:\s*([0-9]{6,})")
    name = _field(text, r"Account Name\s*:\s*([^\n\r<]+)")
    if not (bank and number):
        return None
    return DepositInstructions(
        bank_name=bank.strip(),
        account_number=number.strip(),
        account_name=(name or "First Securities Limited").strip(),
        currency="NGN",
        provider_reference=None,
        raw={"source": "dashboard_funding_blurb"},
    )


def _field(text: str, pattern: str) -> str | None:
    m = re.search(pattern, text, flags=re.I)
    return m.group(1).strip() if m else None
