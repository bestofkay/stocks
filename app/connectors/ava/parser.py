"""Parse the AVA Securities Oracle APEX portal.

Login is a normal form post of ``p_json``. Cash and the equity total are in
the dashboard. Symbol quantity is on the valuation PDF; the live market value
is the dashboard chart (and the market-accounts grid).
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from io import BytesIO

from pypdf import PdfReader

_SKIP_SUBMIT = {
    "p_flow_id",
    "p_flow_step_id",
    "p_instance",
    "p_debug",
    "p_request",
    "p_reload_on_submit",
    "p_page_submission_id",
}

# Fixed x positions on report ST2010-05 (PDF points, origin bottom-left).
_VALUE_BINS: tuple[tuple[str, float, float], ...] = (
    ("symbol", 0, 170),
    ("quantity", 170, 240),
    ("average_cost", 240, 320),
    ("cost_basis", 320, 370),
    ("price", 370, 440),
    ("market_value", 440, 520),
    ("charges", 520, 590),
    ("net_value", 590, 670),
    ("gain", 670, 740),
    ("gain_pct", 740, 790),
    ("weight", 790, 920),
)


class _Inputs(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.inputs: list[dict[str, str]] = []
        self.by_id: dict[str, dict[str, str]] = {}
        self.cks: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        if tag != "input":
            return
        data = {key: (value or "") for key, value in attrs}
        if data.get("id"):
            self.by_id[data["id"]] = data
        if data.get("data-for"):
            self.cks[data["data-for"]] = html.unescape(data.get("value", ""))
        name = data.get("name") or ""
        if not name or not data.get("id"):
            return
        if (data.get("type") or "").lower() == "checkbox":
            return
        self.inputs.append(data)


def decode_js_escapes(value: str) -> str:
    return (
        html.unescape(value)
        .replace("\\u002F", "/")
        .replace("\\u0026", "&")
        .replace("\\/", "/")
    )


def money(value: str | None) -> Decimal | None:
    if value is None:
        return None
    raw = value.replace("NGN", "").replace(",", "").strip()
    if not raw or raw in {"-", "—"}:
        return None
    negative = raw.startswith("(") and raw.endswith(")")
    raw = raw.strip("()%").strip()
    if not raw:
        return None
    try:
        number = Decimal(raw)
    except InvalidOperation:
        return None
    return -number if negative else number


def login_form(page_html: str, username: str, password: str) -> tuple[str, dict[str, str]]:
    """Build the APEX ``wwv_flow.accept`` body for page 109.

    Returns ``(session instance, form fields)``.
    """

    parser = _Inputs()
    parser.feed(page_html)
    fields = parser.by_id
    items: list[dict[str, str]] = []
    for field in parser.inputs:
        name = field["name"]
        if name in _SKIP_SUBMIT:
            continue
        value = html.unescape(field.get("value", ""))
        if name == "P109_USERNAME":
            value = username
        elif name == "P109_PASSWORD":
            value = password
        row = {"n": name, "v": value}
        if name in parser.cks:
            row["ck"] = parser.cks[name]
        items.append(row)
    required = ("pPageItemsProtected", "pSalt", "pInstance", "pPageSubmissionId")
    missing = [name for name in required if name not in fields]
    if missing or not any(item["n"] == "P109_USERNAME" for item in items):
        raise ValueError("AVA login page is missing " + ", ".join(missing or ["P109_USERNAME"]))
    body = {
        "pageItems": {
            "itemsToSubmit": items,
            "protected": html.unescape(fields["pPageItemsProtected"]["value"]),
            "rowVersion": html.unescape(fields.get("pPageItemsRowVersion", {}).get("value", "")),
            "formRegionChecksums": json.loads(
                html.unescape(fields.get("pPageFormRegionChecksums", {}).get("value") or "[]") or "[]"
            ),
        },
        "salt": html.unescape(fields["pSalt"]["value"]),
    }
    instance = html.unescape(fields["pInstance"]["value"])
    form = {
        "p_flow_id": "1300",
        "p_flow_step_id": "109",
        "p_instance": instance,
        "p_debug": "",
        "p_request": "LOGIN",
        "p_reload_on_submit": "S",
        "p_page_submission_id": html.unescape(fields["pPageSubmissionId"]["value"]),
        "p_json": json.dumps(body, separators=(",", ":")),
    }
    return instance, form


def page_meta(page_html: str) -> dict[str, str]:
    def grab(pattern: str) -> str:
        match = re.search(pattern, page_html)
        return html.unescape(match.group(1)) if match else ""

    return {
        "step": grab(r'name="p_flow_step_id" value="(\d+)"'),
        "instance": grab(r'name="p_instance" value="(\d+)"'),
        "salt": grab(r'value="([^"]*)" id="pSalt"'),
        "context": grab(r'value="([^"]*)" id="pContext"'),
    }


def client_identity(page_html: str) -> tuple[str, str]:
    match = re.search(r't-Button-label">(\d+)\s*-\s*([^<]+)', page_html)
    if not match:
        return "", ""
    return match.group(1), re.sub(r"\s+", " ", match.group(2)).strip()


def content_rows(page_html: str) -> list[dict[str, str]]:
    rows = []
    pattern = re.compile(
        r't-ContentRow-title">([^<]*)</h3>\s*'
        r'<div class="t-ContentRow-description">([^<]*)</div>\s*'
        r'</div>\s*<div class="t-ContentRow-misc">([^<]*)</div>',
        re.S,
    )
    for title, description, misc in pattern.findall(page_html):
        rows.append(
            {
                "title": re.sub(r"\s+", " ", title).strip(),
                "description": re.sub(r"\s+", " ", description).strip(),
                "misc": re.sub(r"\s+", " ", misc).strip(),
            }
        )
    return rows


def hidden_value(page_html: str, item_id: str) -> str:
    match = re.search(rf'name="{re.escape(item_id)}" id="{re.escape(item_id)}" value="([^"]*)"', page_html)
    if not match:
        match = re.search(rf'id="{re.escape(item_id)}" value="([^"]*)"', page_html)
    return html.unescape(match.group(1)).strip() if match else ""


def portal_href(page_html: str, slug: str) -> str:
    match = re.search(rf'href="([^"]*portal13001155/{re.escape(slug)}\?[^"]*)"', page_html)
    return decode_js_escapes(match.group(1)) if match else ""


def ajax_ids(page_html: str, widget: str) -> list[tuple[str, str]]:
    """Return ``(region_id, ajax_identifier)`` for an APEX widget init call."""

    found = []
    pattern = re.compile(
        rf'{re.escape(widget)}\(\s*"?(R?\d+)"?\s*,.*?ajaxIdentifier":"([^"]+)"',
        re.S,
    )
    if widget == "jetChart.init":
        pattern = re.compile(r'jetChart\.init\("(R\d+)".*?null,"(UkVHSU9O[^"]+)"\)', re.S)
    for region, ajax_id in pattern.findall(page_html):
        found.append((region, decode_js_escapes(ajax_id)))
    return found


def interactive_report(page_html: str) -> tuple[str, str, str, str]:
    match = re.search(
        r'interactiveReport\(\{"regionId":"(R\d+)".*?"ajaxIdentifier":"([^"]+)"',
        page_html,
    )
    if not match:
        return "", "", "", ""
    region, ajax_id = match.group(1), decode_js_escapes(match.group(2))
    worksheet = re.search(rf'id="{region}_worksheet_id" value="(\d+)"', page_html)
    report = re.search(rf'id="{region}_report_id" value="(\d+)"', page_html)
    return (
        region,
        ajax_id,
        worksheet.group(1) if worksheet else "",
        report.group(1) if report else "",
    )


def irr_rows(report_html: str) -> list[dict[str, str]]:
    headers = re.findall(r'class="a-IRR-headerLink"[^>]*>([^<]+)', report_html)
    rows = []
    for raw in re.findall(r"<tr\s*>(.*?)</tr>", report_html, re.S):
        cells = [
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", cell)).strip()
            for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", raw, re.S)
        ]
        if len(cells) < len(headers):
            continue
        # The first cell is the row link, which has no header label.
        body = cells[-len(headers) :]
        rows.append(dict(zip(headers, body, strict=True)))
    return rows


def chart_series(payload: str) -> list[tuple[str, Decimal]]:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return []
    series = []
    for item in data.get("series") or []:
        name = str(item.get("name") or "").strip()
        points = item.get("items") or []
        if not name or not points:
            continue
        value = money(str(points[0].get("value", "")))
        if value is None:
            continue
        series.append((name, value))
    return series


def pdf_tokens(data: bytes) -> list[tuple[float, float, str]]:
    reader = PdfReader(BytesIO(data))
    if not reader.pages:
        return []
    tokens: list[tuple[float, float, str]] = []

    def visit(text, _cm, tm, _font, _size):
        cleaned = (text or "").strip()
        if cleaned:
            tokens.append((float(tm[5]), float(tm[4]), cleaned))

    reader.pages[0].extract_text(visitor_text=visit)
    return tokens


def valuation_positions(
    tokens: list[tuple[float, float, str]],
) -> tuple[datetime | None, list[dict[str, Decimal | str | None]]]:
    """Symbol rows from the valuation PDF. Totals and the cash line are skipped."""

    as_of: datetime | None = None
    for y_pos, _x_pos, text in tokens:
        if text != "Valuation Date":
            continue
        for other_y, _other_x, other in tokens:
            if abs(other_y - y_pos) > 1.5:
                continue
            try:
                as_of = datetime.strptime(other, "%d-%b-%Y").replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            else:
                break
        break

    lines: dict[int, list[tuple[float, str]]] = {}
    for y_pos, x_pos, text in tokens:
        lines.setdefault(round(y_pos), []).append((x_pos, text))

    positions: list[dict[str, Decimal | str | None]] = []
    for entries in lines.values():
        entries.sort(key=lambda item: item[0])
        label = entries[0][1]
        if entries[0][0] > 80 or label.startswith("="):
            continue
        if label.upper() in {"SYMBOL", "PORTFOLIO", "CASH", "GRAND"}:
            continue
        if any(text == "QUANTITY" for _x, text in entries):
            continue
        bucket: dict[str, list[str]] = {name: [] for name, _lo, _hi in _VALUE_BINS}
        for x_pos, text in entries:
            for name, low, high in _VALUE_BINS:
                if low <= x_pos < high:
                    bucket[name].append(text)
                    break
        symbol = " ".join(bucket["symbol"]).strip()
        quantity = money(bucket["quantity"][0]) if bucket["quantity"] else None
        if not symbol or quantity is None or any(char.isspace() for char in symbol):
            continue
        positions.append(
            {
                "symbol": symbol,
                "quantity": quantity,
                "average_cost": money(bucket["average_cost"][0]) if bucket["average_cost"] else None,
                "cost_basis": money(bucket["cost_basis"][0]) if bucket["cost_basis"] else None,
                "price": money(bucket["price"][0]) if bucket["price"] else None,
                "market_value": money(bucket["market_value"][0]) if bucket["market_value"] else None,
            }
        )
    return as_of, positions


def overlay_live_prices(
    positions: list[dict[str, Decimal | str | None]],
    live_by_symbol: dict[str, Decimal],
) -> list[dict[str, Decimal | str | None]]:
    """Replace a valuation-day market value with the live chart value."""

    overlaid: list[dict[str, Decimal | str | None]] = []
    seen: set[str] = set()
    for row in positions:
        symbol = str(row["symbol"])
        updated = dict(row)
        live = live_by_symbol.get(symbol.upper())
        quantity = row.get("quantity")
        if live is not None:
            updated["market_value"] = live
            updated["live"] = True
            if isinstance(quantity, Decimal) and quantity > 0:
                updated["price"] = (live / quantity).quantize(Decimal("0.01"))
        else:
            updated["live"] = False
        cost = updated.get("cost_basis")
        market_value = updated.get("market_value")
        if isinstance(cost, Decimal) and isinstance(market_value, Decimal):
            updated["unrealized_pnl"] = market_value - cost
        else:
            updated["unrealized_pnl"] = None
        overlaid.append(updated)
        seen.add(symbol.upper())
    for symbol, value in live_by_symbol.items():
        if symbol in seen:
            continue
        overlaid.append(
            {
                "symbol": symbol,
                "quantity": None,
                "average_cost": None,
                "cost_basis": None,
                "price": None,
                "market_value": value,
                "unrealized_pnl": None,
                "live": True,
            }
        )
    return overlaid
