"""AVA portal parser tests. Fixtures are synthetic and contain no credentials."""

from __future__ import annotations

from decimal import Decimal

from app.connectors.ava.parser import (
    chart_series,
    client_identity,
    content_rows,
    hidden_value,
    irr_rows,
    login_form,
    overlay_live_prices,
    valuation_positions,
)

_LOGIN = """
<form>
<input type="hidden" name="p_flow_id" value="1300" id="pFlowId" />
<input type="hidden" name="p_flow_step_id" value="109" id="pFlowStepId" />
<input type="hidden" name="p_instance" value="99" id="pInstance" />
<input type="hidden" name="p_page_submission_id" value="sub" id="pPageSubmissionId" />
<input type="hidden" name="p_request" value="" id="pRequest" />
<input type="hidden" name="p_reload_on_submit" value="S" id="pReloadOnSubmit" />
<input type="hidden" value="salt-1" id="pSalt" />
<input type="hidden" value="PROTECTED" id="pPageItemsProtected" />
<input type="hidden" value="" id="pPageItemsRowVersion" />
<input type="hidden" value="[]" id="pPageFormRegionChecksums" />
<input type="text" name="P109_USERNAME" id="P109_USERNAME" value="" />
<input type="password" name="P109_PASSWORD" id="P109_PASSWORD" value="" />
<input type="hidden" name="P109_RM" id="P109_RM" value="N" />
<input type="hidden" name="PX_URL" id="PX_URL" value="https://example.test/back" />
<input type="hidden" data-for="PX_URL" value="checksum" />
</form>
"""

_DASHBOARD = """
<span class="t-Button-label">001234 - DOE John James</span>
<h3 class="t-ContentRow-title">Equities</h3>
<div class="t-ContentRow-description">Doe John James</div>
</div>
<div class="t-ContentRow-misc">NGN                 819.00</div>
<h3 class="t-ContentRow-title">000012340001</h3>
<div class="t-ContentRow-description">AVA SECURITIES ACCOUNT PLAN</div>
</div>
<div class="t-ContentRow-misc">NGN                 202.32</div>
<h3 class="t-ContentRow-title">000012340002</h3>
<div class="t-ContentRow-description">AVA SECURITIES ACCOUNT PLAN</div>
</div>
<div class="t-ContentRow-misc">NGN                   0.00</div>
"""

_GRID = """
<tr><th><a class="a-IRR-headerLink" href="#">Market</a></th>
<th><a class="a-IRR-headerLink" href="#">Market Value</a></th></tr>
<tr ><td class="a-IRR-linkCol"></td><td>NSE1</td><td>819.00</td></tr>
"""


def test_login_form_submits_credentials_and_checksum():
    instance, form = login_form(_LOGIN, "C1", "secret")
    assert instance == "99"
    assert form["p_request"] == "LOGIN"
    assert '"n":"P109_USERNAME","v":"C1"' in form["p_json"]
    assert '"n":"P109_PASSWORD","v":"secret"' in form["p_json"]
    assert '"n":"PX_URL","v":"https://example.test/back","ck":"checksum"' in form["p_json"]
    assert form["p_json"].index('"pageItems"') < form["p_json"].index('"salt"')
    assert "p_flow_id" not in form["p_json"]


def test_dashboard_identity_cash_and_equity():
    client_id, name = client_identity(_DASHBOARD)
    assert client_id == "001234"
    assert name == "DOE John James"
    rows = content_rows(_DASHBOARD)
    assert rows[0]["title"] == "Equities"
    assert rows[1]["title"] == "000012340001"
    assert rows[2]["misc"].endswith("0.00")


def test_hidden_available_balance_and_grid():
    page = '<input type="hidden" name="P2000000_AVL_VAL" id="P2000000_AVL_VAL" value="                 202.32">'
    assert hidden_value(page, "P2000000_AVL_VAL") == "202.32"
    rows = irr_rows(_GRID)
    assert rows == [{"Market": "NSE1", "Market Value": "819.00"}]


def test_chart_series_skips_empty():
    payload = '{"series":[{"name":"Cash","items":[{"value":202.32}]},{"name":"FCMB","items":[{"value":819}]},{"name":"Empty","items":[]}]}'
    assert chart_series(payload) == [("Cash", Decimal("202.32")), ("FCMB", Decimal("819"))]


def test_valuation_rows_and_live_overlay():
    tokens = [
        (410.0, 22.0, "Valuation Date"),
        (410.0, 110.0, "22-Nov-2026"),
        (348.4, 27.0, "SYMBOL"),
        (348.4, 186.1, "QUANTITY"),
        (332.0, 28.0, "FCMB"),
        (332.0, 217.1, "70"),
        (332.0, 250.0, "11.40"),
        (332.0, 335.5, "797.68"),
        (332.0, 382.0, "10.95"),
        (332.0, 464.5, "766.50"),
        (320.0, 28.0, "= NSE1 TOTAL - 0138060168"),
        (320.0, 464.5, "766.50"),
        (300.0, 28.0, "= CASH - 000012340001"),
        (300.0, 464.5, "202.32"),
    ]
    as_of, rows = valuation_positions(tokens)
    assert as_of is not None and as_of.day == 22
    assert len(rows) == 1
    assert rows[0]["symbol"] == "FCMB"
    assert rows[0]["quantity"] == Decimal("70")
    assert rows[0]["average_cost"] == Decimal("11.40")
    assert rows[0]["cost_basis"] == Decimal("797.68")
    assert rows[0]["market_value"] == Decimal("766.50")

    live = overlay_live_prices(rows, {"FCMB": Decimal("819")})
    assert live[0]["market_value"] == Decimal("819")
    assert live[0]["price"] == Decimal("819") / Decimal("70")
    assert live[0]["unrealized_pnl"] == Decimal("819") - Decimal("797.68")
    assert live[0]["live"] is True
