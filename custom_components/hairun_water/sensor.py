"""Sensor platform for 青岛海润自来水."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HairunConfigEntry
from .const import DOMAIN, FRONTEND_PATH, HOST, MANUFACTURER
from .coordinator import HairunCoordinator, HairunEntryData

CURRENCY_CNY = "CNY"


@dataclass(frozen=True, kw_only=True)
class HairunSensorDescription(SensorEntityDescription):
    """海润自来水传感器描述。"""

    value_fn: Callable[[HairunEntryData], Any]
    attr_fn: Callable[[HairunEntryData], dict[str, Any]] | None = None


def _pay_status(data: HairunEntryData) -> str | None:
    """缴费状态，规则同前端：押金 ≥ 户总欠费为已结清。"""
    water = data.water
    if water.deposit is None or water.total_cash is None:
        return None
    return "已结清" if water.deposit >= water.total_cash else "待缴费"


def _arrears_attrs(data: HairunEntryData) -> dict[str, Any]:
    return {
        "户违约金": data.water.late_cash,
        "押金": data.water.deposit,
        "缴费状态": _pay_status(data),
    }


def _bill_history(data: HairunEntryData) -> list[dict[str, Any]]:
    """账单明细，只取白名单字段（原始记录含户号等，不能整条透出）。"""
    history = []
    for record in data.water.read_flow:
        items = record.get("list")
        history.append(
            {
                "抄表日期": record.get("dateB"),
                "账期": record.get("payMon"),
                "用水量": record.get("wUse"),
                "水费": record.get("allFee"),
                "垃圾处理费": record.get("jFee"),
                "上次读数": record.get("lpointer"),
                "本次读数": record.get("npointer"),
                "费用项": [
                    {
                        "名称": item.get("feeName"),
                        "单价": item.get("price"),
                        "数量": item.get("quantity"),
                        "金额": item.get("fee"),
                        "缴费状态": item.get("feeYN"),
                    }
                    for item in (items if isinstance(items, list) else [])
                    if isinstance(item, dict)
                ],
            }
        )
    return history


def _last_bill_attrs(data: HairunEntryData) -> dict[str, Any]:
    return {
        "账期": data.water.last_pay_mon,
        "本期水量": data.water.last_bill_use,
        "垃圾处理费": data.water.last_bill_jfee,
        "账单明细": _bill_history(data),
    }


def _parse_pay_mon(value: Any) -> tuple[int, int] | None:
    """把账期 "202612" 解析成 (2026, 12)。"""
    text = str(value or "").strip()
    if len(text) != 6 or not text.isdigit():
        return None
    year, month = int(text[:4]), int(text[4:])
    return (year, month) if 1 <= month <= 12 else None


def _prev_month(year: int, month: int) -> tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)


def _fmt_month(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def _previous_record(data: HairunEntryData, pay: tuple[int, int]) -> dict | None:
    """账单明细里账期早于最近账单的最近一条，即上一次抄表。"""
    older = [
        (parsed, record)
        for record in data.water.read_flow
        if (parsed := _parse_pay_mon(record.get("payMon"))) and parsed < pay
    ]
    return max(older, key=lambda item: item[0])[1] if older else None


def _last_bill_months(data: HairunEntryData) -> tuple[str, str] | None:
    """最近账单覆盖的用水月份 (起, 止)。

    账期是抄表所在月（如 202612 于 12-01 抄表），用水截止到上个月；
    起始月是上一期账期所在月（两月一抄时为 202610 → 10、11 两个月）。
    """
    pay = _parse_pay_mon(data.water.last_pay_mon)
    if pay is None:
        return None
    end = _prev_month(*pay)
    previous = _previous_record(data, pay)
    start = _parse_pay_mon(previous.get("payMon")) if previous else None
    if start is None or start > end:
        start = end
    return _fmt_month(*start), _fmt_month(*end)


def _last_bill_month(data: HairunEntryData) -> str | None:
    months = _last_bill_months(data)
    if months is None:
        return None
    start, end = months
    return end if start == end else f"{start}~{end}"


def _last_bill_month_attrs(data: HairunEntryData) -> dict[str, Any]:
    pay = _parse_pay_mon(data.water.last_pay_mon)
    months = _last_bill_months(data)
    current = next(
        (
            record
            for record in data.water.read_flow
            if pay and _parse_pay_mon(record.get("payMon")) == pay
        ),
        None,
    )
    previous = _previous_record(data, pay) if pay else None
    return {
        "账期": _fmt_month(*pay) if pay else None,
        "起始月份": months[0] if months else None,
        "结束月份": months[1] if months else None,
        "上次抄表日期": previous.get("dateB") if previous else None,
        "本次抄表日期": current.get("dateB") if current else None,
    }


def _tier_sort(data: HairunEntryData) -> int | None:
    """当前所处阶梯序号（1 起）。"""
    water = data.water
    if water.tier_step == 1:
        return 1
    if not water.current_tier:
        return None
    for tier in water.tier_ranges:
        if tier.get("name") == water.current_tier:
            try:
                return int(tier.get("sort"))
            except (TypeError, ValueError):
                return None
    return None


def _current_price(data: HairunEntryData) -> float | None:
    """当前阶梯单价：tierStep==1 时取第 1 阶梯，否则按 currentTier 查找。"""
    sort = _tier_sort(data)
    prices = data.water.prices
    if sort is None or not 1 <= sort <= len(prices):
        return None
    return prices[sort - 1]


def _price_attrs(data: HairunEntryData) -> dict[str, Any]:
    water = data.water
    attrs: dict[str, Any] = {}
    for idx, price in enumerate(water.prices, start=1):
        if price is not None:
            attrs[f"第{idx}阶梯单价"] = price
    attrs.update(
        {
            "污水处理费单价": water.slop_price,
            "阶梯累计用水量": water.tier_use,
            "阶梯起始年月": water.tier_date,
            "当前阶梯": water.current_tier,
            "阶梯区间": [
                {"名称": t.get("name"), "区间": t.get("baseUseQuantity")}
                for t in water.tier_ranges
            ],
        }
    )
    return attrs


SENSORS: tuple[HairunSensorDescription, ...] = (
    HairunSensorDescription(
        key="total_arrears",
        translation_key="total_arrears",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_CNY,
        value_fn=lambda d: d.water.total_cash,
        attr_fn=_arrears_attrs,
    ),
    HairunSensorDescription(
        key="meter_reading",
        translation_key="meter_reading",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda d: d.water.meter_reading,
        attr_fn=lambda d: {"抄表日期": d.water.reading_date},
    ),
    HairunSensorDescription(
        key="last_bill_amount",
        translation_key="last_bill_amount",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_CNY,
        value_fn=lambda d: d.water.last_bill_fee,
        attr_fn=_last_bill_attrs,
    ),
    HairunSensorDescription(
        key="last_bill_month",
        translation_key="last_bill_month",
        icon="mdi:calendar-month",
        value_fn=_last_bill_month,
        attr_fn=_last_bill_month_attrs,
    ),
    HairunSensorDescription(
        key="last_bill_usage",
        translation_key="last_bill_usage",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        value_fn=lambda d: d.water.last_bill_use,
    ),
    HairunSensorDescription(
        key="year_usage",
        translation_key="year_usage",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda d: d.water.year_use,
    ),
    HairunSensorDescription(
        key="year_fee",
        translation_key="year_fee",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_CNY,
        value_fn=lambda d: d.water.year_fee,
    ),
    HairunSensorDescription(
        key="current_price",
        translation_key="current_price",
        native_unit_of_measurement=f"{CURRENCY_CNY}/m³",
        value_fn=_current_price,
        attr_fn=_price_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HairunConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensors."""
    coordinator = entry.runtime_data
    entities: list[HairunSensor] = []
    for water_id in coordinator.data:
        for description in SENSORS:
            entities.append(HairunSensor(coordinator, water_id, description))
    async_add_entities(entities)


class HairunSensor(CoordinatorEntity[HairunCoordinator], SensorEntity):
    """一个海润自来水传感器。"""

    entity_description: HairunSensorDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: HairunCoordinator,
        water_id: str,
        description: HairunSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self._water_id = water_id
        self.entity_description = description
        self._attr_unique_id = f"{water_id}_{description.key}"
        entry = coordinator.data[water_id]
        name = entry.user.user_name or water_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, water_id)},
            manufacturer=MANUFACTURER,
            name=f"{name} ({water_id})",
            model="水表",
            configuration_url=f"{HOST}{FRONTEND_PATH}",
        )

    @property
    def _entry(self) -> HairunEntryData | None:
        return self.coordinator.data.get(self._water_id)

    @property
    def available(self) -> bool:
        return super().available and self._entry is not None

    @property
    def native_value(self) -> Any:
        entry = self._entry
        if entry is None:
            return None
        return self.entity_description.value_fn(entry)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        entry = self._entry
        if entry is None or self.entity_description.attr_fn is None:
            return None
        return self.entity_description.attr_fn(entry)
