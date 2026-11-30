# Adding a New Broker Provider

New providers require **only** a connector package, tests, and registration. Do not modify portfolio, auth, sync, or database core services for provider-specific logic.

## Steps

1. Create package:

```text
app/connectors/mybroker/
  __init__.py
  connector.py
  selectors.py      # browser connectors
  parser.py
```

2. Implement `BrokerConnector` and decorate:

```python
from app.connectors.base import BrokerConnector
from app.connectors.registry import register_connector

@register_connector("mybroker")
class MyBrokerConnector(BrokerConnector):
    @classmethod
    def metadata(cls) -> ProviderMetadata:
        ...

    async def authenticate(self, credentials, options=None):
        ...

    async def get_accounts(self):
        ...

    async def get_holdings(self, account):
        ...

    async def disconnect(self):
        ...
```

3. Set `implementation_status` honestly:
   - `registered` — stub only
   - `scaffolded` — structure + partial inspection
   - `operational` — verified with integration tests

4. Add unit tests with HTML/JSON fixtures (no live credentials).
5. Add `scripts/record_<id>_flow.py` (read-only live check; credentials from env vars,
   redacted transcript to `logs/`). Promote to `operational` only after it passes.
6. Restart the app — providers sync into MySQL on startup via discovery.
7. Confirm `GET /api/v1/providers/mybroker` returns metadata.

## Shared platforms

If a new broker runs software already supported, subclass the shared base instead of writing a new connector:

- Zanibal E-Business Suite / "IW" portals: `app/connectors/zanibal_iw/base.py`
- NaYa OMS etrade portals: `app/connectors/naya_oms/base.py`
- Caladata Folio / CitiTrader (`/customers/` + `folio/authCustomer`): `app/connectors/caladata_folio/base.py`

## Rules

- Approved domains only for browser automation.
- Never invent undocumented APIs.
- Never return secrets in API responses or logs.
- Portfolio sync is read-only by default. Optional write capabilities (`deposit_instructions`, `orders`) must use observed provider APIs only — never invent endpoints. Do not implement withdrawals/transfers unless explicitly scoped.
- Arbitrary user-uploaded connector code is not allowed.

## Current connectors

| Provider id | Status | Notes |
|-------------|--------|-------|
| `afrinvestor` | operational | Hybrid Playwright + observed APIs |
| `morgan` | operational | Modern app (Turnstile + DOM scrape); see [MORGAN.md](MORGAN.md) |
| `cardinalstone` | operational | Authenticated HTTP (Bearer JWT, no browser); see [CARDINALSTONE.md](CARDINALSTONE.md) |
| `investnaija` | operational | Authenticated HTTP (JWT + uuid); see [INVESTNAIJA.md](INVESTNAIJA.md) |
| `fundvine` | operational | NaYa OMS cookies + ASMX JSON; see [FUNDVINE.md](FUNDVINE.md) |
| `iconstock` | operational | NaYa OMS cookies + ASMX JSON; see [ICONSTOCK.md](ICONSTOCK.md) |
| `atlas` | operational | Caladata Folio cookies + WebSocket; see [ATLAS.md](ATLAS.md) |
| `smadac` | operational | Caladata Folio white-label (SMATrade); see [SMADAC.md](SMADAC.md) |
| `ava` | operational | Oracle APEX portal (dashboard, valuation PDF, live chart); see [AVA.md](AVA.md) |
| `coronation` | operational | Cookie JWT + AES-GCM API; see [CORONATION.md](CORONATION.md) |
| `meritrade` | operational | Bearer + X-Registration-Key API; see [MERITRADE.md](MERITRADE.md) |
| `capex` | scaffolded | Capex Next.js BFF (login upstream 502); see [CAPEX.md](CAPEX.md) |
| `capitalbancorp` | operational | Blazor TradePal dashboard scrape; see [CAPITALBANCORP.md](CAPITALBANCORP.md) |
| `vetiva` | scaffolded | Authenticated HTTP (Bearer JWT, no browser); see [VETIVA.md](VETIVA.md) |
| `wstc` | scaffolded | Zanibal E-Business Suite subclass; see [ZANIBAL_IW.md](ZANIBAL_IW.md) |
| `sisl` | scaffolded | Zanibal E-Business Suite subclass; see [ZANIBAL_IW.md](ZANIBAL_IW.md) |
| `firstsecurities` | scaffolded | Zanibal E-Business Suite subclass (rotating login AES enkey + First Bank deposits); see [ZANIBAL_IW.md](ZANIBAL_IW.md) |
| `pacsecurities` | operational | MyWealthCare NextAuth + tRPC subclass; see [MYWEALTHCARE.md](MYWEALTHCARE.md) |
| `investmountain` | operational | Tradebook ABP Bearer TokenAuth (:21021); see [INVESTMOUNTAIN.md](INVESTMOUNTAIN.md) |
| `cordros` | scaffolded | Authenticated HTTP via SymPlus gateway; see [CORDROS.md](CORDROS.md) |
| `investnow` | scaffolded | Browser-driven (site encrypts login fields; never re-implemented); see [INVESTNOW.md](INVESTNOW.md) |
| `example_broker` | registered | Template only |
