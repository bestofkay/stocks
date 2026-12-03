"""Afrinvestor throttling: SPA noise blocking, read retries, and error mapping."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.connectors.afrinvestor import api_paths
from app.connectors.afrinvestor import connector as afr
from app.core.errors import AppError, ErrorCode

THROTTLED = (429, {"message": "Too many attempts. Please wait a minute and try again."})


class FakeResponse:
    def __init__(self, status: int, body: Any, headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._text = json.dumps(body)
        self.headers = headers or {}

    async def text(self) -> str:
        return self._text


class FakeRequest:
    def __init__(self, responses: list[tuple[int, Any]]) -> None:
        self._responses = list(responses)
        self.calls: list[str] = []

    async def _next(self, method: str, url: str) -> FakeResponse:
        self.calls.append(method)
        status, body = self._responses.pop(0)
        return FakeResponse(status, body)

    async def get(self, url: str) -> FakeResponse:
        return await self._next("GET", url)

    async def post(self, url: str, data: str = "", headers: dict | None = None) -> FakeResponse:
        return await self._next("POST", url)


class FakePage:
    def __init__(self, responses: list[tuple[int, Any]]) -> None:
        self.request = FakeRequest(responses)


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    recorded: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        recorded.append(seconds)

    monkeypatch.setattr(afr.asyncio, "sleep", fake_sleep)
    return recorded


def _connector(responses: list[tuple[int, Any]]) -> afr.AfrinvestConnector:
    c = afr.AfrinvestConnector()
    c._page = FakePage(responses)  # type: ignore[assignment]
    return c


async def test_get_retries_after_rate_limit_then_succeeds(sleeps: list[float]) -> None:
    c = _connector([THROTTLED, (200, {"total_balance": 10})])
    payload = await c._api_get_json(api_paths.WALLET)
    assert payload == {"total_balance": 10}
    assert c._page.request.calls == ["GET", "GET"]
    assert sleeps == [afr._RATE_LIMIT_WAIT_S]


async def test_message_only_throttle_is_detected(sleeps: list[float]) -> None:
    c = _connector([(400, {"message": "Too many attempts. Please wait"}), (200, [])])
    assert await c._api_get_json(api_paths.PORTFOLIO_LIST) == []
    assert len(sleeps) == 1


async def test_get_gives_up_with_rate_limited_error(sleeps: list[float]) -> None:
    c = _connector([THROTTLED] * (afr._RATE_LIMIT_RETRIES + 1))
    with pytest.raises(AppError) as exc:
        await c._api_get_json(api_paths.WALLET)
    assert exc.value.code == ErrorCode.RATE_LIMITED
    assert exc.value.status_code == 429
    assert "Too many attempts" in exc.value.message
    assert len(sleeps) == afr._RATE_LIMIT_RETRIES


async def test_post_is_never_retried(sleeps: list[float]) -> None:
    c = _connector([THROTTLED, (200, {"ok": True})])
    with pytest.raises(AppError) as exc:
        await c._api_post_json(api_paths.EQUITY_BUY, {"quantity": 1})
    assert exc.value.code == ErrorCode.RATE_LIMITED
    assert c._page.request.calls == ["POST"]
    assert sleeps == []


async def test_other_errors_are_not_retried(sleeps: list[float]) -> None:
    c = _connector([(404, {"message": "Not Found"})])
    with pytest.raises(AppError) as exc:
        await c._api_get_json(api_paths.EQUITY_ORDERS)
    assert exc.value.code == ErrorCode.VALIDATION_ERROR
    assert sleeps == []


def test_retry_after_header_is_respected_and_capped() -> None:
    assert afr._retry_after_seconds({"retry-after": "5"}) == 5
    assert afr._retry_after_seconds({"retry-after": "9999"}) == afr._RATE_LIMIT_MAX_WAIT_S
    assert afr._retry_after_seconds({}) == afr._RATE_LIMIT_WAIT_S
    assert afr._retry_after_seconds({"retry-after": "soon"}) == afr._RATE_LIMIT_WAIT_S


@pytest.mark.parametrize(
    "url",
    [
        "https://afrinvestor.com/api/all/notifications?page=1&per_page=25",
        "https://afrinvestor.com/api/all/invest/equities?marketId=NGX&per_page=100&page=1",
        "https://afrinvestor.com/api/all/invest/equities/market-movers/TOP_VALUE_GAINER",
        "https://afrinvestor.com/api/all/invest/equities/news",
        "https://afrinvestor.com/api/all/market-data/token",
    ],
)
def test_spa_dashboard_calls_are_blocked(url: str) -> None:
    assert afr._is_spa_noise(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://afrinvestor.com/api/auth/login",
        "https://afrinvestor.com/api/all/user-info",
        "https://afrinvestor.com/api/all/portfolio/list",
        "https://afrinvestor.com/api/all/wallet",
        "https://afrinvestor.com/api/all/invest/equities/buy",
        "https://afrinvestor.com/api/all/invest/equities/orders?portfolioId=x",
        "https://afrinvestor.com/home",
    ],
)
def test_login_and_connector_calls_are_not_blocked(url: str) -> None:
    assert not afr._is_spa_noise(url)
