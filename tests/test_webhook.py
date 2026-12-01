"""webhook 测试：解析校验、接收新 cookie 后写入 entry 并刷新、拒绝非法输入。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("homeassistant")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from homeassistant.components import webhook  # noqa: E402
from homeassistant.const import CONF_WEBHOOK_ID  # noqa: E402
from homeassistant.util.aiohttp import MockRequest  # noqa: E402

from custom_components.hairun_water.api import (  # noqa: E402
    HairunApiError,
    HairunAuthError,
)
from custom_components.hairun_water.credential_webhook import (  # noqa: E402
    PayloadError,
    parse_payload,
)

from ha_harness import (  # noqa: E402
    COOKIE_A,
    COOKIE_B,
    WEBHOOK_ID,
    FakeApi,
    entity_id,
    make_entry,
    start_hass,
    stop_hass,
)

VALIDATE = "custom_components.hairun_water.credential_webhook.async_validate_cookie"


# ---- parse_payload ----


def test_parse_payload_accepts_valid_cookie():
    assert parse_payload(json.dumps({"cookie": COOKIE_B, "extra": 1})) == COOKIE_B
    assert parse_payload(json.dumps({"cookie": "a-_Z" * 8})) == "a-_Z" * 8


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "",
        json.dumps([COOKIE_B]),
        json.dumps({"token": COOKIE_B}),
        json.dumps({"cookie": 123}),
        json.dumps({"cookie": None}),
        json.dumps({"cookie": "A" * 31}),
        json.dumps({"cookie": "A" * 129}),
        json.dumps({"cookie": "A" * 40 + ";x"}),
        json.dumps({"cookie": "A" * 40 + "=x"}),
        json.dumps({"cookie": "A" * 20 + " " + "A" * 20}),
        json.dumps({"cookie": "A" * 42 + "\n"}),
    ],
)
def test_parse_payload_rejects_invalid(text):
    with pytest.raises(PayloadError) as info:
        parse_payload(text)
    assert info.value.status == 400
    assert info.value.code == "invalid_payload"


# ---- 通过 HA webhook 调用 ----


async def _post(hass, body: str | bytes, webhook_id: str = WEBHOOK_ID):
    content = body.encode() if isinstance(body, str) else body
    resp = await webhook.async_handle_webhook(
        hass,
        webhook_id,
        MockRequest(content=content, mock_source="test", method="POST"),
    )
    return resp.status, (json.loads(resp.body) if resp.body else None)


def _reauth_flows(hass):
    return [
        f
        for f in hass.config_entries.flow.async_progress()
        if f["context"].get("source") == "reauth"
    ]


def _cookie_body(cookie: str) -> str:
    return json.dumps({"cookie": cookie})


def _run(test):
    """在新 hass 中加载 entry 后执行 test(hass, entry, api)。"""

    async def run(tmp_path, *, auth_error=False):
        hass = await start_hass(tmp_path)
        api = FakeApi()
        api.auth_error = auth_error
        try:
            with api.patch():
                entry = make_entry({"cookie": COOKIE_A, CONF_WEBHOOK_ID: WEBHOOK_ID})
                await hass.config_entries.async_add(entry)
                await hass.async_block_till_done()
                await test(hass, entry, api)
        finally:
            await stop_hass(hass)

    return run


def test_new_cookie_updates_entry_and_refreshes(tmp_path):
    async def test(hass, entry, api):
        eid = entity_id(hass)
        assert hass.states.get(eid).state == "12.5"
        api.total_cash = 30.0
        with patch(VALIDATE, AsyncMock(return_value=api.users)) as validate:
            status, body = await _post(hass, _cookie_body(COOKIE_B))
        assert status == 200
        assert body == {"ok": True, "result": "updated", "refreshed": True}
        validate.assert_awaited_once_with(COOKIE_B)
        assert entry.data["cookie"] == COOKIE_B
        assert entry.runtime_data._client.cookie == COOKIE_B
        assert api.cookies[-1] == COOKIE_B
        await hass.async_block_till_done()
        assert hass.states.get(eid).state == "30.0"

    asyncio.run(_run(test)(tmp_path))


def test_invalid_payload_rejected_without_validation(tmp_path):
    async def test(hass, entry, api):
        with patch(VALIDATE, AsyncMock(return_value=api.users)) as validate:
            for body in ["{}", "garbage", _cookie_body("A" * 31), _cookie_body("x;y" * 20)]:
                status, data = await _post(hass, body)
                assert status == 400
                assert data == {"ok": False, "error": "invalid_payload"}
            validate.assert_not_awaited()
        assert entry.data["cookie"] == COOKIE_A

    asyncio.run(_run(test)(tmp_path))


def test_oversized_body_rejected(tmp_path):
    async def test(hass, entry, api):
        body = json.dumps({"cookie": COOKIE_B, "pad": ""})
        body = body[:-2] + "x" * (1025 - len(body)) + '"}'
        assert len(body.encode()) == 1025
        with patch(VALIDATE, AsyncMock(return_value=api.users)) as validate:
            status, data = await _post(hass, body)
            validate.assert_not_awaited()
        assert status == 413
        assert data == {"ok": False, "error": "payload_too_large"}
        assert entry.data["cookie"] == COOKIE_A

    asyncio.run(_run(test)(tmp_path))


def test_upstream_auth_error_rejected(tmp_path):
    async def test(hass, entry, api):
        with patch(VALIDATE, AsyncMock(side_effect=HairunAuthError("401"))):
            status, data = await _post(hass, _cookie_body(COOKIE_B))
        assert status == 401
        assert data == {"ok": False, "error": "invalid_auth"}
        assert entry.data["cookie"] == COOKIE_A
        assert entry.runtime_data._client.cookie == COOKIE_A

    asyncio.run(_run(test)(tmp_path))


def test_upstream_api_error_rejected(tmp_path):
    async def test(hass, entry, api):
        with patch(VALIDATE, AsyncMock(side_effect=HairunApiError("down"))):
            status, data = await _post(hass, _cookie_body(COOKIE_B))
        assert status == 502
        assert data == {"ok": False, "error": "cannot_connect"}
        with patch(VALIDATE, AsyncMock(return_value=[])):
            status, data = await _post(hass, _cookie_body(COOKIE_B))
        assert status == 400
        assert data == {"ok": False, "error": "no_users"}
        assert entry.data["cookie"] == COOKIE_A

    asyncio.run(_run(test)(tmp_path))


def test_same_cookie_unchanged(tmp_path):
    async def test(hass, entry, api):
        calls = len(api.cookies)
        with patch(VALIDATE, AsyncMock(return_value=api.users)) as validate:
            status, data = await _post(hass, _cookie_body(COOKIE_A))
            validate.assert_not_awaited()
        assert status == 200
        assert data == {"ok": True, "result": "unchanged"}
        assert len(api.cookies) == calls

    asyncio.run(_run(test)(tmp_path))


def test_push_after_expiry_recovers(tmp_path):
    async def test(hass, entry, api):
        coordinator = entry.runtime_data
        api.auth_error = True
        await coordinator.async_refresh()
        assert coordinator.auth_expired is True
        eid = entity_id(hass)
        assert hass.states.get(eid).state == "12.5"

        api.auth_error = False
        api.total_cash = 7.0
        with patch(VALIDATE, AsyncMock(return_value=api.users)):
            status, data = await _post(hass, _cookie_body(COOKIE_B))
        assert status == 200
        assert data == {"ok": True, "result": "updated", "refreshed": True}
        assert coordinator.auth_expired is False
        await hass.async_block_till_done()
        assert hass.states.get(eid).state == "7.0"

    asyncio.run(_run(test)(tmp_path))


def test_push_without_data_reloads_and_creates_entities(tmp_path):
    async def test(hass, entry, api):
        assert entity_id(hass) is None
        assert _reauth_flows(hass)
        api.auth_error = False
        with patch(VALIDATE, AsyncMock(return_value=api.users)):
            status, data = await _post(hass, _cookie_body(COOKIE_B))
        assert status == 200
        assert data == {"ok": True, "result": "reloading"}
        await hass.async_block_till_done()
        assert entry.data["cookie"] == COOKIE_B
        eid = entity_id(hass)
        assert eid is not None
        assert hass.states.get(eid).state == "12.5"
        assert api.cookies[-1] == COOKIE_B
        assert _reauth_flows(hass) == []

    asyncio.run(_run(test)(tmp_path, auth_error=True))


def test_unknown_webhook_id_not_handled(tmp_path):
    async def test(hass, entry, api):
        status, data = await _post(hass, _cookie_body(COOKIE_B), webhook_id="f" * 64)
        assert status == 200
        assert data is None
        assert entry.data["cookie"] == COOKIE_A

    asyncio.run(_run(test)(tmp_path))
