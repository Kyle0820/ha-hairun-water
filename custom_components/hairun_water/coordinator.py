"""DataUpdateCoordinator for 青岛海润自来水."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    BindUser,
    HairunApiClient,
    HairunApiError,
    HairunAuthError,
    WaterData,
    new_session,
)
from .const import CONF_COOKIE, DOMAIN

_LOGGER = logging.getLogger(__name__)


@dataclass
class HairunEntryData:
    """每个户号的聚合数据。"""

    user: BindUser
    water: WaterData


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

    async def async_shutdown(self) -> None:
        """关闭协调器时释放会话。"""
        await super().async_shutdown()
        await self._session.close()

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
            return data
        except HairunAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except HairunApiError as err:
            raise UpdateFailed(str(err)) from err
        finally:
            self._save_cookie()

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
