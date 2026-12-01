"""Webhook：接收 Shadowrocket 脚本推送的新 cookie。

请求：POST /api/webhook/<webhook_id>，body `{"cookie": "<__Host-DeepTry-WeChat-Bff 的值>"}`。
新 cookie 先用独立会话请求上游验证，通过后才写入 config entry 并立即刷新。
响应统一为 JSON：`{"ok": true, "result": ...}` 或 `{"ok": false, "error": ...}`。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from aiohttp import web

from homeassistant.const import CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant

from .api import HairunApiError, HairunAuthError, async_validate_cookie
from .const import CONF_COOKIE, COOKIE_PATTERN, DOMAIN, WEBHOOK_MAX_BODY

_LOGGER = logging.getLogger(__name__)


class PayloadError(Exception):
    """webhook 请求不合法。"""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def parse_payload(text: str) -> str:
    """解析请求体，返回 cookie 值；不合法抛 PayloadError。"""
    try:
        payload = json.loads(text)
    except ValueError as err:
        raise PayloadError("invalid_payload", 400) from err
    if not isinstance(payload, dict):
        raise PayloadError("invalid_payload", 400)
    cookie = payload.get(CONF_COOKIE)
    if not isinstance(cookie, str) or not COOKIE_PATTERN.fullmatch(cookie):
        raise PayloadError("invalid_payload", 400)
    return cookie


def _mask(value: str) -> str:
    return f"{value[:4]}…(len={len(value)})"


def _ok(**data: Any) -> web.Response:
    return web.json_response({"ok": True, **data})


def _error(code: str, status: int) -> web.Response:
    return web.json_response({"ok": False, "error": code}, status=status)


async def async_handle_webhook(
    hass: HomeAssistant, webhook_id: str, request: web.Request
) -> web.Response:
    """处理推送请求。"""
    entry = next(
        (
            e
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.data.get(CONF_WEBHOOK_ID) == webhook_id
        ),
        None,
    )
    coordinator = getattr(entry, "runtime_data", None) if entry else None
    if coordinator is None:
        return _error("not_ready", 503)

    length = getattr(request, "content_length", None)
    if length is not None and length > WEBHOOK_MAX_BODY:
        return _error("payload_too_large", 413)
    text = await request.text()
    if len(text.encode()) > WEBHOOK_MAX_BODY:
        return _error("payload_too_large", 413)
    try:
        cookie = parse_payload(text)
    except PayloadError as err:
        _LOGGER.debug("webhook 请求不合法: %s", err.code)
        return _error(err.code, err.status)

    async with coordinator.credential_lock:
        if cookie == entry.data.get(CONF_COOKIE) and not coordinator.auth_expired:
            return _ok(result="unchanged")
        try:
            users = await async_validate_cookie(cookie)
        except HairunAuthError:
            _LOGGER.info("推送的 cookie %s 未通过上游校验", _mask(cookie))
            return _error("invalid_auth", 401)
        except (HairunApiError, TimeoutError):
            _LOGGER.warning("校验推送的 cookie 时无法连接服务器")
            return _error("cannot_connect", 502)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("校验推送的 cookie 时发生未知错误")
            return _error("unknown", 500)
        if not users:
            return _error("no_users", 400)

        _LOGGER.info("已收到推送的新 cookie %s", _mask(cookie))
        result, refreshed = await coordinator.async_apply_credential(cookie)
    if result == "reloading":
        return _ok(result=result)
    return _ok(result=result, refreshed=refreshed)
