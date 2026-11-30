"""The 青岛海润自来水 (Hairun Water) integration."""
from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import (
    CONF_COOKIE,
    CONF_SCAN_INTERVAL_HOURS,
    DEFAULT_SCAN_INTERVAL_HOURS,
    DOMAIN,
)
from .coordinator import HairunCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]

type HairunConfigEntry = ConfigEntry[HairunCoordinator]


def _update_interval(entry: HairunConfigEntry) -> timedelta:
    hours = entry.options.get(CONF_SCAN_INTERVAL_HOURS, DEFAULT_SCAN_INTERVAL_HOURS)
    return timedelta(hours=hours)


async def async_setup_entry(hass: HomeAssistant, entry: HairunConfigEntry) -> bool:
    """Set up 青岛海润自来水 from a config entry."""
    cookie = entry.data[CONF_COOKIE]
    coordinator = HairunCoordinator(hass, entry, cookie, _update_interval(entry))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HairunConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.async_shutdown()
    return unload_ok


async def _async_update_listener(
    hass: HomeAssistant, entry: HairunConfigEntry
) -> None:
    """更新间隔变更后重新加载。

    cookie 续期写回 entry.data 也会触发本监听器，此时间隔未变，不需要重载。
    """
    if _update_interval(entry) != entry.runtime_data.update_interval:
        await hass.config_entries.async_reload(entry.entry_id)
