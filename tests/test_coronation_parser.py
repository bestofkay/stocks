"""Coronation Wealth parser unit tests (no live credentials)."""

from __future__ import annotations

from decimal import Decimal

from app.connectors.coronation import parser
from app.connectors.coronation.connector import decrypt_payload, maybe_decrypt
import base64
import json
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from app.connectors.coronation import api_paths


def test_accounts_and_cash_from_profile():
    profile = {
        "user": {"id": 1, "first_name": "JOHN", "last_name": "DOE", "name": "JOHN DOE"},
        "mongo_id": "abc123",
    }
    bal = {"Data": {"wallet": {"available_balance": 1500.5, "current_balance": 1500.5}}}
    accts = parser.accounts_from_profile(profile, equities_balance=bal)
    assert len(accts) == 2
    assert accts[0].external_account_id.startswith("equities:")
    assert accts[0].cash_balance == Decimal("1500.5")
    assert accts[1].external_account_id.startswith("funds:")


def test_holdings_from_portfolio_full():
    full = {
        "Data": {
            "userStocks": [
                {
                    "symbol": "GTCO",
                    "name": "GTCO PLC",
                    "restQuantity": 10,
                    "buyPrice": 100,
                    "currentPrice": 119.2,
                    "startValue": 1000,
                    "currentValue": 1192,
                    "valueChange": 192,
                }
            ],
            "userFunds": [{"productCode": "CMF", "productName": "Coronation Money Market", "currentValue": 5000}],
        }
    }
    eq = parser.holdings_from_portfolio_full(full, account_kind="equities")
    assert len(eq) == 1
    assert eq[0].symbol == "GTCO"
    assert eq[0].quantity == Decimal("10")
    funds = parser.holdings_from_portfolio_full(full, account_kind="funds")
    assert len(funds) == 1
    assert funds[0].symbol == "CMF"


def test_instruments_from_explore():
    rows = [
        {"symbol": "GTCO", "name": "GTCO PLC", "close": "119.2", "currency": "NGN", "isHidden": False},
        {"symbol": "ZENITHBANK", "name": "ZENITH", "close": "50", "isHidden": True},
    ]
    result = parser.instruments_from_explore(rows, search="GT", page=1, per_page=10)
    assert result.total == 1
    assert result.instruments[0].symbol == "GTCO"


def test_deposit_from_bank_details():
    dep = parser.deposit_from_bank_details(
        {"investment_account": {"BankName": "Wema Bank", "AccountNumber": "1234567890", "AccountName": "JOHN"}},
    )
    assert dep.account_number == "1234567890"
    assert dep.bank_name == "Wema Bank"


def test_aes_gcm_roundtrip_decrypt():
    key = base64.b64decode(api_paths.AES_GCM_KEY_B64)
    iv = b"\x01" * 12
    plaintext = json.dumps({"hello": "world"}).encode()
    ct = AESGCM(key).encrypt(iv, plaintext, None)
    payload = base64.b64encode(iv + ct).decode()
    assert decrypt_payload(payload) == {"hello": "world"}
    assert maybe_decrypt({"encrypted": True, "payload": payload}) == {"hello": "world"}
    assert maybe_decrypt({"success": True, "data": {"encrypted": True, "payload": payload}})["data"] == {
        "hello": "world"
    }
