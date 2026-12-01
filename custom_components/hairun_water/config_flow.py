"""Config flow for 青岛海润自来水."""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.components import webhook
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.network import NoURLAvailableError

from .api import (
    HairunApiError,
    HairunAuthError,
    async_validate_cookie,
    normalize_cookie,
)
from .const import (
    CONF_COOKIE,
    CONF_SCAN_INTERVAL_HOURS,
    CONF_WEBHOOK_LOCAL_ONLY,
    DEFAULT_SCAN_INTERVAL_HOURS,
    DEFAULT_WEBHOOK_LOCAL_ONLY,
    DOMAIN,
    MAX_SCAN_INTERVAL_HOURS,
    MIN_SCAN_INTERVAL_HOURS,
)

_LOGGER = logging.getLogger(__name__)

TITLE = "青岛海润自来水"

STEP_USER_SCHEMA = vol.Schema({vol.Required(CONF_COOKIE): str})


async def _validate_cookie(cookie: str) -> str | None:
    """校验 cookie，成功返回 None，失败返回错误码。"""
    if not cookie:
        return "invalid_cookie"
    try:
        users = await async_validate_cookie(cookie)
    except HairunAuthError:
        return "invalid_auth"
    except HairunApiError:
        return "cannot_connect"
    except Exception:  # noqa: BLE001
        _LOGGER.exception("校验 cookie 时发生未知错误")
        return "unknown"
    if not users:
        return "no_users"
    return None


def _webhook_url(hass: HomeAssistant, webhook_id: str) -> str:
    """完整 webhook 地址；HA 未配置访问地址时给出占位写法。"""
    try:
        return webhook.async_generate_url(hass, webhook_id)
    except NoURLAvailableError:
        return "http://<HA地址>:8123" + webhook.async_generate_path(webhook_id)


class HairunConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for 青岛海润自来水."""

    VERSION = 1
    MINOR_VERSION = 2

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            cookie = normalize_cookie(user_input[CONF_COOKIE])
            error = await _validate_cookie(cookie)
            if error is None:
                await self.async_set_unique_id(DOMAIN)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=TITLE,
                    data={
                        CONF_COOKIE: cookie,
                        CONF_WEBHOOK_ID: webhook.async_generate_id(),
                    },
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            cookie = normalize_cookie(user_input[CONF_COOKIE])
            error = await _validate_cookie(cookie)
            if error is None:
                return self.async_update_reload_and_abort(
                    self._get_reauth_entry(),
                    data_updates={CONF_COOKIE: cookie},
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_USER_SCHEMA,
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> HairunOptionsFlow:
        return HairunOptionsFlow()


class HairunOptionsFlow(OptionsFlow):
    """管理更新间隔与 webhook 选项，并显示 webhook ID/地址。"""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        options = self.config_entry.options
        current = options.get(CONF_SCAN_INTERVAL_HOURS, DEFAULT_SCAN_INTERVAL_HOURS)
        local_only = options.get(CONF_WEBHOOK_LOCAL_ONLY, DEFAULT_WEBHOOK_LOCAL_ONLY)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL_HOURS, default=current
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(
                        min=MIN_SCAN_INTERVAL_HOURS, max=MAX_SCAN_INTERVAL_HOURS
                    ),
                ),
                vol.Required(CONF_WEBHOOK_LOCAL_ONLY, default=local_only): bool,
            }
        )
        webhook_id = self.config_entry.data.get(CONF_WEBHOOK_ID, "")
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            description_placeholders={
                "webhook_id": webhook_id,
                "webhook_url": _webhook_url(self.hass, webhook_id),
            },
        )
