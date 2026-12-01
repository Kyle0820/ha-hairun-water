"""协调器集成测试：凭证过期保留数值、重启恢复、迁移、选项。

在内存 HA 实例中加载集成，上游 API 全部替换为合成数据，不联网。
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

import pytest

pytest.importorskip("homeassistant")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from homeassistant.config_entries import ConfigEntryState  # noqa: E402
from homeassistant.const import CONF_WEBHOOK_ID, STATE_UNAVAILABLE  # noqa: E402

from ha_harness import (  # noqa: E402
    COOKIE_A,
    DOMAIN,
    WEBHOOK_ID,
    FakeApi,
    entity_id,
    make_entry,
    start_hass,
    stop_hass,
)


def _entry(**kw):
    return make_entry({"cookie": COOKIE_A, CONF_WEBHOOK_ID: WEBHOOK_ID}, **kw)


def _reauth_flows(hass):
    return [
        f
        for f in hass.config_entries.flow.async_progress()
        if f["handler"] == DOMAIN and f["context"].get("source") == "reauth"
    ]


def test_auth_failure_keeps_values(tmp_path):
    async def run():
        hass = await start_hass(tmp_path)
        api = FakeApi()
        try:
            with api.patch():
                entry = _entry()
                await hass.config_entries.async_add(entry)
                await hass.async_block_till_done()
                eid = entity_id(hass)
                assert hass.states.get(eid).state == "12.5"

                api.auth_error = True
                api.total_cash = 99.0
                coordinator = entry.runtime_data
                await coordinator.async_refresh()
                await hass.async_block_till_done()

                state = hass.states.get(eid)
                assert state.state == "12.5"
                assert state.state != STATE_UNAVAILABLE
                assert coordinator.auth_expired is True
                assert coordinator.last_update_success is True
                assert _reauth_flows(hass) == []
                assert entry.state is ConfigEntryState.LOADED
        finally:
            await stop_hass(hass)

    asyncio.run(run())


def test_restart_with_expired_cookie_restores_values(tmp_path):
    async def first():
        hass = await start_hass(tmp_path)
        try:
            with FakeApi().patch():
                await hass.config_entries.async_add(_entry(entry_id="e1"))
                await hass.async_block_till_done()
                assert hass.states.get(entity_id(hass)).state == "12.5"
        finally:
            await stop_hass(hass)

    async def second():
        hass = await start_hass(tmp_path)
        api = FakeApi()
        api.auth_error = True
        try:
            with api.patch():
                entry = hass.config_entries.async_get_entry("e1")
                if entry is None:
                    await hass.config_entries.async_add(_entry(entry_id="e1"))
                else:
                    assert await hass.config_entries.async_setup("e1")
                await hass.async_block_till_done()
                entry = hass.config_entries.async_get_entry("e1")
                assert entry.state is ConfigEntryState.LOADED
                assert entry.runtime_data.auth_expired is True
                assert hass.states.get(entity_id(hass)).state == "12.5"
                assert _reauth_flows(hass) == []
        finally:
            await stop_hass(hass)

    asyncio.run(first())
    asyncio.run(second())


def test_no_cache_and_expired_starts_reauth(tmp_path):
    async def run():
        hass = await start_hass(tmp_path)
        api = FakeApi()
        api.auth_error = True
        try:
            with api.patch():
                entry = _entry()
                await hass.config_entries.async_add(entry)
                await hass.async_block_till_done()
                assert entry.state is ConfigEntryState.LOADED
                assert entity_id(hass) is None
                assert len(_reauth_flows(hass)) == 1
                assert WEBHOOK_ID in hass.data["webhook"]
        finally:
            await stop_hass(hass)

    asyncio.run(run())


def test_migration_adds_webhook_id(tmp_path):
    async def run():
        hass = await start_hass(tmp_path)
        try:
            with FakeApi().patch():
                entry = make_entry({"cookie": COOKIE_A}, minor_version=1)
                await hass.config_entries.async_add(entry)
                await hass.async_block_till_done()
                assert entry.state is ConfigEntryState.LOADED
                assert entry.minor_version == 2
                webhook_id = entry.data[CONF_WEBHOOK_ID]
                assert re.fullmatch(r"[0-9a-f]{64}", webhook_id)
                assert webhook_id in hass.data["webhook"]
                assert entry.data["cookie"] == COOKIE_A
        finally:
            await stop_hass(hass)

    asyncio.run(run())


def test_options_show_webhook_and_toggle_local_only(tmp_path):
    async def run():
        hass = await start_hass(tmp_path)
        try:
            with FakeApi().patch():
                entry = _entry()
                await hass.config_entries.async_add(entry)
                await hass.async_block_till_done()
                assert hass.data["webhook"][WEBHOOK_ID]["local_only"] is False

                result = await hass.config_entries.options.async_init(entry.entry_id)
                placeholders = result["description_placeholders"]
                assert placeholders["webhook_id"] == WEBHOOK_ID
                assert placeholders["webhook_url"].endswith(f"/api/webhook/{WEBHOOK_ID}")

                result = await hass.config_entries.options.async_configure(
                    result["flow_id"],
                    {"scan_interval_hours": 2, "webhook_local_only": True},
                )
                await hass.async_block_till_done()
                assert entry.options["webhook_local_only"] is True
                assert entry.state is ConfigEntryState.LOADED
                assert entry.runtime_data.webhook_local_only is True
                assert hass.data["webhook"][WEBHOOK_ID]["local_only"] is True
        finally:
            await stop_hass(hass)

    asyncio.run(run())
