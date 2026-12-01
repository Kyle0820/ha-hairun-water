"""DataUpdateCoordinator for 青岛海润自来水."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.core import DOMAIN as HOMEASSISTANT_DOMAIN, HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    BindUser,
    HairunApiClient,
    HairunApiError,
    HairunAuthError,
    WaterData,
    new_session,
)
from .const import CONF_COOKIE, DOMAIN, STORAGE_VERSION

_LOGGER = logging.getLogger(__name__)


@dataclass
class HairunEntryData:
    """每个户号的聚合数据。"""

    user: BindUser
    water: WaterData


def _build(cls: type, raw: Any) -> Any:
    """按 dataclass 字段过滤未知键后构造。"""
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in raw.items() if k in names})


def _serialize(data: dict[str, HairunEntryData]) -> dict[str, Any]:
    return {
        water_id: {"user": asdict(item.user), "water": asdict(item.water)}
        for water_id, item in data.items()
    }


def _deserialize(raw: Any) -> dict[str, HairunEntryData]:
    try:
        return {
            water_id: HairunEntryData(
                user=_build(BindUser, item["user"]),
                water=_build(WaterData, item["water"]),
            )
            for water_id, item in raw.items()
        }
    except (TypeError, ValueError, AttributeError, KeyError) as err:
        _LOGGER.debug("缓存数据无法解析，忽略: %s", err)
        return {}


class HairunCoordinator(DataUpdateCoordinator[dict[str, HairunEntryData]]):
    """用 cookie 定时拉取所有绑定户的数据。"""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        cookie: str,
        update_interval: timedelta,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=update_interval,
            config_entry=entry,
        )
        self._session = new_session()
        self._client = HairunApiClient(self._session, cookie)
        self._users: list[BindUser] | None = None
        self.auth_expired = False
        self.credential_lock = asyncio.Lock()
        self.webhook_local_only = False
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._cached: dict[str, HairunEntryData] = {}

    async def async_shutdown(self) -> None:
        """关闭协调器时释放会话。"""
        await super().async_shutdown()
        await self._session.close()

    async def async_load_cache(self) -> None:
        """读取上次成功取到的数据，凭证过期时用于保留数值。"""
        raw = await self._store.async_load()
        data = raw.get("data", {}) if isinstance(raw, dict) else {}
        self._cached = _deserialize(data)

    async def _async_update_data(self) -> dict[str, HairunEntryData]:
        try:
            users = await self._client.async_get_bind_users()
            if not users:
                raise UpdateFailed("未查询到绑定户")
            self._users = users
            now = datetime.now()
            data: dict[str, HairunEntryData] = {}
            for user in users:
                water = await self._client.async_fetch_water_data(user, now)
                data[user.water_id] = HairunEntryData(user=user, water=water)
        except HairunAuthError as err:
            return self._handle_auth_failure(err)
        except HairunApiError as err:
            raise UpdateFailed(str(err)) from err
        finally:
            self._save_cookie()
        self.auth_expired = False
        self._cached = data
        await self._store.async_save({"data": _serialize(data)})
        return data

    def _handle_auth_failure(
        self, err: HairunAuthError
    ) -> dict[str, HairunEntryData]:
        """凭证过期：保留上次数值；完全没有历史数据时才发起 reauth。"""
        if self.auth_expired:
            _LOGGER.debug("凭证仍处于过期状态: %s", err)
        else:
            _LOGGER.warning("凭证已过期，传感器保留上次数值，等待推送新 Cookie")
        self.auth_expired = True
        cached = self.data or self._cached
        if cached:
            return cached
        self.config_entry.async_start_reauth(self.hass)
        return {}

    async def async_apply_credential(self, cookie: str) -> tuple[str, bool]:
        """写入 webhook 推送的新 cookie 并立即刷新。

        返回 (result, refreshed)；没有任何实体时重载 entry 以创建实体。
        """
        entry = self.config_entry
        had_data = bool(self.data)
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_COOKIE: cookie}
        )
        self._abort_reauth_flows()
        if not had_data:
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
            return "reloading", False
        self._client.set_cookie(cookie)
        await self.async_refresh()
        return "updated", self.last_update_success and not self.auth_expired

    def _abort_reauth_flows(self) -> None:
        """新 cookie 已通过校验，撤掉进行中的 reauth 提醒。"""
        entry = self.config_entry
        flow = self.hass.config_entries.flow
        for progress in flow.async_progress_by_handler(
            DOMAIN, match_context={"entry_id": entry.entry_id, "source": SOURCE_REAUTH}
        ):
            flow.async_abort(progress["flow_id"])
            ir.async_delete_issue(
                self.hass,
                HOMEASSISTANT_DOMAIN,
                f"config_entry_reauth_{DOMAIN}_{entry.entry_id}",
            )

    def _save_cookie(self) -> None:
        """服务器下发了新 cookie 时写回配置，重启后继续使用。"""
        entry = self.config_entry
        if entry is None or self._client.cookie == entry.data.get(CONF_COOKIE):
            return
        _LOGGER.debug("cookie 已续期，写回配置")
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_COOKIE: self._client.cookie}
        )

    @property
    def users(self) -> list[BindUser]:
        return self._users or []
