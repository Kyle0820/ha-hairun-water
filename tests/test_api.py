"""API 客户端离线测试：鉴权错误映射、cookie 续期与规范化、超时分类。

不依赖 Home Assistant，用假的 aiohttp 会话返回真实加密的响应信封。
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from multidict import CIMultiDict

_PKG_DIR = (
    Path(__file__).resolve().parent.parent / "custom_components" / "hairun_water"
)
_PKG_NAME = "_hr_api_pkg"
_pkg = types.ModuleType(_PKG_NAME)
_pkg.__path__ = [str(_PKG_DIR)]
sys.modules[_PKG_NAME] = _pkg


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        f"{_PKG_NAME}.{name}", _PKG_DIR / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"{_PKG_NAME}.{name}"] = module
    spec.loader.exec_module(module)
    return module


const = _load("const")
crypto = _load("crypto")
api = _load("api")

COOKIE = "old-cookie-value"
NEW_COOKIE = "new-cookie-value"


class FakeResponse:
    def __init__(self, status: int, headers: CIMultiDict, text: str) -> None:
        self.status = status
        self.headers = headers
        self._text = text

    async def text(self) -> str:
        return self._text

    async def __aenter__(self) -> FakeResponse:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None


class FakeSession:
    """按顺序返回预设响应；记录请求头。"""

    def __init__(self, responders: list) -> None:
        self._responders = list(responders)
        self.requests: list[dict[str, str]] = []
        self.closed = False

    def post(self, url: str, *, data: bytes, headers: dict, timeout: Any):
        self.requests.append(headers)
        return self._responders.pop(0)()

    async def close(self) -> None:
        self.closed = True


@pytest.fixture
def captured(monkeypatch):
    """包装 build_request，记录每次请求的会话密钥与 requestId。"""
    keys: list[tuple[bytes, str]] = []
    real = api.build_request

    def wrapper(*args, **kwargs):
        envelope, key = real(*args, **kwargs)
        keys.append((key, envelope["requestId"]))
        return envelope, key

    monkeypatch.setattr(api, "build_request", wrapper)
    return keys


def _encrypted(captured, payload: dict, set_cookies: list[str] | None = None):
    """构造一个返回加密业务 JSON 的响应工厂。"""

    def factory() -> FakeResponse:
        key, request_id = captured[-1]
        content_type = "application/json; charset=utf-8"
        nonce = os.urandom(12)
        ciphertext = crypto.sm4_gcm_encrypt(
            key,
            nonce,
            json.dumps(payload).encode("utf-8"),
            crypto.response_aad(request_id, 200, content_type),
        )
        envelope = {
            "version": 1,
            "requestId": request_id,
            "statusCode": 200,
            "contentType": content_type,
            "nonce": crypto.b64url_encode(nonce),
            "ciphertext": crypto.b64url_encode(ciphertext),
        }
        headers = CIMultiDict({"Content-Type": const.CONTENT_TYPE_RESPONSE})
        for value in set_cookies or []:
            headers.add("Set-Cookie", value)
        return FakeResponse(200, headers, json.dumps(envelope))

    return factory


def _plain(status: int, headers: dict[str, str] | None = None, body: str = "{}"):
    def factory() -> FakeResponse:
        hdrs = CIMultiDict({"Content-Type": "application/json"})
        for name, value in (headers or {}).items():
            hdrs.add(name, value)
        return FakeResponse(status, hdrs, body)

    return factory


def _run(coro):
    return asyncio.run(coro)


# ---- normalize_cookie ----


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("  abc_DEF-123  ", "abc_DEF-123"),
        (f"{const.COOKIE_NAME}=abc_DEF-123", "abc_DEF-123"),
        (f"foo=1; {const.COOKIE_NAME}=abc_DEF-123; bar=2", "abc_DEF-123"),
        ("", ""),
    ],
)
def test_normalize_cookie(text, expected):
    assert api.normalize_cookie(text) == expected


# ---- 鉴权错误映射 ----


def test_http_401_raises_auth_error(captured):
    session = FakeSession(
        [_plain(401, {"WWW-Authenticate": "DeepTry.WeChat.Bff"})]
    )
    client = api.HairunApiClient(session, COOKIE)
    with pytest.raises(api.HairunAuthError):
        _run(client.async_get_bind_users())


def test_www_authenticate_without_401_raises_auth_error(captured):
    session = FakeSession(
        [_plain(403, {"WWW-Authenticate": "DeepTry.WeChat.Bff"})]
    )
    client = api.HairunApiClient(session, COOKIE)
    with pytest.raises(api.HairunAuthError):
        _run(client.async_get_bind_users())


def test_business_code_401_raises_auth_error(captured):
    session = FakeSession(
        [_encrypted(captured, {"code": 401, "message": "expired", "data": None})]
    )
    client = api.HairunApiClient(session, COOKIE)
    with pytest.raises(api.HairunAuthError):
        _run(client.async_get_bind_users())


def test_business_error_code_raises_api_error_not_auth(captured):
    session = FakeSession(
        [_encrypted(captured, {"code": 2016, "message": "bad", "data": None})]
    )
    client = api.HairunApiClient(session, COOKIE)
    with pytest.raises(api.HairunApiError) as info:
        _run(client.async_get_bind_users())
    assert not isinstance(info.value, api.HairunAuthError)


def test_other_http_error_raises_api_error(captured):
    session = FakeSession([_plain(500)])
    client = api.HairunApiClient(session, COOKIE)
    with pytest.raises(api.HairunApiError) as info:
        _run(client.async_get_bind_users())
    assert not isinstance(info.value, api.HairunAuthError)


# ---- cookie 续期 ----


def test_set_cookie_renews_cookie(captured):
    payload = {"code": 0, "data": [{"waterID": "1", "userName": "u"}]}
    session = FakeSession(
        [
            _encrypted(
                captured,
                payload,
                [
                    "other=1; path=/",
                    f"{const.COOKIE_NAME}={NEW_COOKIE}; path=/; secure; httponly",
                ],
            ),
            _encrypted(captured, payload),
        ]
    )
    client = api.HairunApiClient(session, COOKIE)
    users = _run(client.async_get_bind_users())
    assert [u.water_id for u in users] == ["1"]
    assert client.cookie == NEW_COOKIE
    # 后续请求使用新 cookie
    _run(client.async_get_bind_users())
    assert session.requests[1]["Cookie"] == f"{const.COOKIE_NAME}={NEW_COOKIE}"


def test_empty_set_cookie_is_ignored(captured):
    clearing = (
        f"{const.COOKIE_NAME}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/"
    )
    session = FakeSession(
        [
            _plain(
                401,
                {"WWW-Authenticate": "DeepTry.WeChat.Bff", "Set-Cookie": clearing},
            )
        ]
    )
    client = api.HairunApiClient(session, COOKIE)
    with pytest.raises(api.HairunAuthError):
        _run(client.async_get_bind_users())
    assert client.cookie == COOKIE


# ---- 可选接口失败时降级，鉴权失败时不降级 ----


def _fetch_responders(captured, *, last_pay):
    ok = lambda data: _encrypted(captured, {"code": 0, "data": data})  # noqa: E731
    return [
        ok({"userTotalCash": "12.5"}),  # getUserCash
        ok({"wlSum": "100", "tierStep": 1, "price": "3.4"}),  # getUserInfo
        last_pay,  # getLastPayMonAnalysis
        ok({"wUse": "10", "allFee": "40"}),  # getYearSumData
        ok([{"currentTier": "第一阶梯"}]),  # getReadFlow
    ]


def test_optional_api_error_degrades(captured):
    from datetime import datetime

    session = FakeSession(
        _fetch_responders(
            captured,
            last_pay=_encrypted(captured, {"code": 500, "message": "x"}),
        )
    )
    client = api.HairunApiClient(session, COOKIE)
    user = api.BindUser(water_id="1", user_name="", meter_addr="")
    data = _run(client.async_fetch_water_data(user, datetime(2026, 5, 1)))
    assert data.total_cash == 12.5
    assert data.last_bill_fee is None
    assert data.year_use == 10.0
    assert data.current_tier == "第一阶梯"


def test_optional_api_auth_error_propagates(captured):
    from datetime import datetime

    session = FakeSession(
        _fetch_responders(
            captured,
            last_pay=_plain(401, {"WWW-Authenticate": "DeepTry.WeChat.Bff"}),
        )
    )
    client = api.HairunApiClient(session, COOKIE)
    user = api.BindUser(water_id="1", user_name="", meter_addr="")
    with pytest.raises(api.HairunAuthError):
        _run(client.async_fetch_water_data(user, datetime(2026, 5, 1)))


# ---- config flow 校验的超时分类 ----


def test_validate_cookie_outer_timeout_is_api_error(monkeypatch, captured):
    class SlowResponse(FakeResponse):
        async def __aenter__(self):
            await asyncio.sleep(1)
            return self

    session = FakeSession([lambda: SlowResponse(200, CIMultiDict(), "")])
    monkeypatch.setattr(api, "new_session", lambda: session)
    monkeypatch.setattr(api, "REQUEST_TIMEOUT", 0.01)
    with pytest.raises(api.HairunApiError) as info:
        _run(api.async_validate_cookie(COOKIE))
    assert not isinstance(info.value, api.HairunAuthError)
    assert session.closed
