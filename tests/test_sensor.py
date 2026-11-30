"""传感器取值规则测试：当前阶梯单价与缴费状态。

需要安装 Home Assistant（sensor 模块依赖 HA），未安装时跳过。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("homeassistant")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from custom_components.hairun_water.api import BindUser, WaterData  # noqa: E402
from custom_components.hairun_water.coordinator import HairunEntryData  # noqa: E402
from custom_components.hairun_water.sensor import (  # noqa: E402
    _current_price,
    _pay_status,
)

PRICES = [3.4, 4.5, 6.8, None]
RANGES = [
    {"name": "第一阶梯", "sort": "1"},
    {"name": "第二阶梯", "sort": "2"},
    {"name": "第三阶梯", "sort": "3"},
]


def _data(**kwargs) -> HairunEntryData:
    water = WaterData(prices=list(PRICES), tier_ranges=list(RANGES))
    for key, value in kwargs.items():
        setattr(water, key, value)
    return HairunEntryData(
        user=BindUser(water_id="1", user_name="", meter_addr=""), water=water
    )


def test_tier_step_1_uses_first_price():
    assert _current_price(_data(tier_step=1, current_tier="第三阶梯")) == 3.4


def test_current_tier_lookup():
    assert _current_price(_data(tier_step=3, current_tier="第二阶梯")) == 4.5


def test_unknown_tier_returns_none():
    assert _current_price(_data(tier_step=3, current_tier="未知")) is None


def test_missing_tier_returns_none():
    assert _current_price(_data(tier_step=3, current_tier=None)) is None


def test_sort_out_of_range_returns_none():
    data = _data(
        tier_step=3,
        current_tier="第九阶梯",
        tier_ranges=[{"name": "第九阶梯", "sort": "9"}],
    )
    assert _current_price(data) is None


def test_bad_sort_returns_none():
    data = _data(
        tier_step=3,
        current_tier="第一阶梯",
        tier_ranges=[{"name": "第一阶梯", "sort": "x"}],
    )
    assert _current_price(data) is None


@pytest.mark.parametrize(
    ("deposit", "total", "expected"),
    [
        (50.0, 30.0, "已结清"),
        (30.0, 30.0, "已结清"),
        (10.0, 30.0, "待缴费"),
        (None, 30.0, None),
        (10.0, None, None),
    ],
)
def test_pay_status(deposit, total, expected):
    assert _pay_status(_data(deposit=deposit, total_cash=total)) == expected
