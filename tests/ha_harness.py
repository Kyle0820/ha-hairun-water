"""内存 Home Assistant 实例，供集成级测试使用（不联网）。"""

from __future__ import annotations

import contextlib
from pathlib import Path
from types import MappingProxyType
from typing import Any
from unittest.mock import patch

from homeassistant import loader
from homeassistant.config_entries import ConfigEntries, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry,
    category_registry,
    device_registry,
    entity_registry,
    floor_registry,
    issue_registry,
    label_registry,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DOMAIN = "hairun_water"


async def start_hass(config_dir: Path) -> HomeAssistant:
    """在 config_dir 下启动一个最小 HA 实例，并挂上本仓库的 custom_components。"""
    config_dir.mkdir(parents=True, exist_ok=True)
    link = config_dir / "custom_components"
    if not link.exists():
        link.symlink_to(REPO_ROOT / "custom_components")
    hass = HomeAssistant(str(config_dir))
    hass.config.skip_pip = True
    hass.config.time_zone = "Asia/Shanghai"
    loader.async_setup(hass)
    await area_registry.async_load(hass)
    await floor_registry.async_load(hass)
    await label_registry.async_load(hass)
    await category_registry.async_load(hass)
    await device_registry.async_load(hass)
    await entity_registry.async_load(hass)
    await issue_registry.async_load(hass)
    hass.config_entries = ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    # 跳过 http 组件（它需要 hass.auth），webhook 只依赖其注册的视图
    hass.config.components.update({"http", "webhook"})
    return hass


def make_entry(
    data: dict[str, Any],
    *,
    entry_id: str | None = None,
    minor_version: int = 2,
    options: dict[str, Any] | None = None,
) -> ConfigEntry:
    kwargs: dict[str, Any] = {}
    if entry_id is not None:
        kwargs["entry_id"] = entry_id
    return ConfigEntry(
        version=1,
        minor_version=minor_version,
        domain=DOMAIN,
        title="青岛海润自来水",
        data=data,
        options=options or {},
        source="user",
        unique_id=DOMAIN,
        discovery_keys=MappingProxyType({}),
        **kwargs,
    )


async def stop_hass(hass: HomeAssistant) -> None:
    for entry in hass.config_entries.async_entries():
        await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    await hass.async_stop(force=True)


# ---- 合成数据与上游 API 替身 ----

COOKIE_A = "A" * 43
COOKIE_B = "B" * 43
WEBHOOK_ID = "0" * 64
WATER_ID = "0000000001"


class FakeApi:
    """替换 HairunApiClient 的取数方法，记录每次请求用的 cookie。"""

    def __init__(self) -> None:
        from custom_components.hairun_water.api import BindUser

        self.users = [BindUser(water_id=WATER_ID, user_name="测试户", meter_addr="测试地址")]
        self.total_cash = 12.5
        self.auth_error = False
        self.cookies: list[str] = []

    def patch(self):
        from custom_components.hairun_water.api import (
            HairunApiClient,
            HairunAuthError,
            WaterData,
        )

        fake = self

        async def get_bind_users(client):
            fake.cookies.append(client.cookie)
            if fake.auth_error:
                raise HairunAuthError("account/getBindUser 鉴权失败")
            return list(fake.users)

        async def fetch_water_data(client, user, now):
            return WaterData(total_cash=fake.total_cash, meter_reading=100.0)

        stack = contextlib.ExitStack()
        stack.enter_context(
            patch.object(HairunApiClient, "async_get_bind_users", get_bind_users)
        )
        stack.enter_context(
            patch.object(HairunApiClient, "async_fetch_water_data", fetch_water_data)
        )
        return stack


def entity_id(hass: HomeAssistant, key: str = "total_arrears") -> str | None:
    return entity_registry.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{WATER_ID}_{key}"
    )
