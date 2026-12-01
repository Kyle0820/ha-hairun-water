"""青岛海润自来水（微信公众号 DeepTry 网关）异步 API 客户端。

鉴权链路（已通过抓包验证）：
1. 微信内打开公众号页面，经 bff/wechat/login 跳转微信 OAuth（snsapi_base），
   回调 GET bff/wechat/callback?code=... 返回 302，并通过 Set-Cookie 下发
   HttpOnly cookie __Host-DeepTry-WeChat-Bff（有效期 8 小时）。
2. 之后所有 api/v1/* 请求都在 Cookie 头中携带该值；cookie 失效时网关返回
   HTTP 401（WWW-Authenticate: DeepTry.WeChat.Bff，JSON 明文），只能重新认证。
3. 业务请求/响应经 SM2 + SM4-GCM 加密信封传输（见 crypto 模块）。所有接口
   都是 GET 语义，以 POST 发送，原始方法放在 X-Original-Method 头。
4. 若响应中带有新的 __Host-DeepTry-WeChat-Bff Set-Cookie，客户端会更新内存
   中的 cookie，由上层写回配置。
"""
from __future__ import annotations

import asyncio
import calendar
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import aiohttp

from .const import (
    API_PREFIX,
    APP_ID,
    AUTHORIZATION,
    CONTENT_TYPE_REQUEST,
    CONTENT_TYPE_RESPONSE,
    COOKIE_NAME,
    FRONTEND_PATH,
    HOST,
    REQUEST_TIMEOUT,
    RESPONSE_CODE_SUCCESS,
)
from .crypto import build_request, decrypt_response, encode_query

_LOGGER = logging.getLogger(__name__)

# 网关在 cookie 无效时返回的 WWW-Authenticate 方案名
_AUTH_SCHEME = "DeepTry.WeChat.Bff"


class HairunApiError(Exception):
    """接口调用失败（网络或业务错误）。"""


class HairunAuthError(HairunApiError):
    """cookie 失效或鉴权失败，需要重新认证。"""


def _user_agent() -> str:
    return (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
        "MicroMessenger/8.0.47 NetType/WIFI Language/zh_CN"
    )


def normalize_cookie(text: str) -> str:
    """从用户输入中提取 cookie 值。

    接受纯值、"__Host-DeepTry-WeChat-Bff=xxx" 或整段 Cookie 头。
    """
    text = (text or "").strip()
    marker = f"{COOKIE_NAME}="
    if marker in text:
        text = text.split(marker, 1)[1].split(";", 1)[0]
    return text.strip()


def _cookie_from_set_cookie(header: str) -> str | None:
    """从一条 Set-Cookie 头中取出凭证 cookie 的非空值。"""
    name, sep, value = header.split(";", 1)[0].partition("=")
    if not sep or name.strip() != COOKIE_NAME:
        return None
    value = value.strip()
    return value or None


@dataclass
class BindUser:
    """一个绑定户（对应一块水表）。"""

    water_id: str
    """户号，业务接口主键。"""
    user_name: str
    meter_addr: str
    user_type: str = ""
    bill_type: str = ""
    branch_id: str = ""


@dataclass
class WaterData:
    """一个户号的欠费、读数、阶梯与账单数据。"""

    # 欠费（getUserCash / getUserInfo）
    total_cash: float | None = None
    late_cash: float | None = None
    deposit: float | None = None
    # 表读数（getUserInfo）
    meter_reading: float | None = None
    reading_date: str | None = None
    # 阶梯（getUserInfo）
    prices: list[float | None] = field(default_factory=list)
    """price、price2、price3、price4，对应第 1–4 阶梯单价。"""
    slop_price: float | None = None
    tier_step: int | None = None
    tier_use: float | None = None
    tier_date: str | None = None
    # 最近账单（getLastPayMonAnalysis）
    last_pay_mon: str | None = None
    last_bill_use: float | None = None
    last_bill_fee: float | None = None
    last_bill_jfee: float | None = None
    # 本年累计（getYearSumData）
    year_use: float | None = None
    year_fee: float | None = None
    # 账单历史（getReadFlow，新→旧，原始记录）
    read_flow: list[dict[str, Any]] = field(default_factory=list)
    current_tier: str | None = None
    tier_ranges: list[dict[str, Any]] = field(default_factory=list)


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_str(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


class HairunApiClient:
    """青岛海润自来水 API 客户端。"""

    def __init__(self, session: aiohttp.ClientSession, cookie: str) -> None:
        # session 应使用 DummyCookieJar，cookie 由本类手动管理。
        self._session = session
        self._cookie = cookie

    @property
    def cookie(self) -> str:
        """当前 cookie 值（服务器续期后会更新）。"""
        return self._cookie

    def set_cookie(self, cookie: str) -> None:
        """替换为新推送的 cookie。"""
        self._cookie = cookie

    def _headers(self, method: str) -> dict[str, str]:
        return {
            "Authorization": AUTHORIZATION,
            "X-Original-Method": method,
            "Content-Type": CONTENT_TYPE_REQUEST,
            "Accept": "*/*",
            "Cookie": f"{COOKIE_NAME}={self._cookie}",
            "Origin": HOST,
            "Referer": f"{HOST}{FRONTEND_PATH}",
            "User-Agent": _user_agent(),
        }

    def _update_cookie(self, resp: aiohttp.ClientResponse) -> None:
        for header in resp.headers.getall("Set-Cookie", []):
            value = _cookie_from_set_cookie(header)
            if value and value != self._cookie:
                _LOGGER.debug("服务器下发了新的 cookie，已更新")
                self._cookie = value

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """以 GET 语义调用一个加密接口，返回解密后的 data。"""
        method = "GET"
        if params:
            params = {**params, "appID": APP_ID}
        encoded_path = f"{API_PREFIX}{path}"
        envelope, sm4_key = build_request(
            method, encoded_path, encode_query(params or {}), None
        )
        body = json.dumps(envelope, separators=(",", ":"))
        try:
            async with self._session.post(
                f"{HOST}{encoded_path}",
                data=body.encode("utf-8"),
                headers=self._headers(method),
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                self._update_cookie(resp)
                www_auth = resp.headers.get("WWW-Authenticate", "")
                if resp.status == 401 or _AUTH_SCHEME in www_auth:
                    raise HairunAuthError(f"{path} 鉴权失败，cookie 可能已过期")
                text = await resp.text()
                status = resp.status
                content_type = resp.headers.get("Content-Type", "")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HairunApiError(f"请求 {path} 失败: {err}") from err

        if not 200 <= status < 300:
            raise HairunApiError(f"{path} HTTP {status}: {text[:200]}")
        if not content_type.startswith(CONTENT_TYPE_RESPONSE):
            raise HairunApiError(
                f"{path} 响应不是加密信封（{content_type}）: {text[:200]}"
            )
        try:
            plaintext = decrypt_response(
                json.loads(text), sm4_key, envelope["requestId"], status
            )
            payload = json.loads(plaintext)
        except (ValueError, TypeError) as err:
            raise HairunApiError(f"{path} 响应解密失败: {err}") from err
        if not isinstance(payload, dict):
            raise HairunApiError(f"{path} 响应格式异常")

        code = payload.get("code")
        if code == 401:
            raise HairunAuthError(f"{path} 会话失效: {payload.get('message')}")
        if code != RESPONSE_CODE_SUCCESS:
            raise HairunApiError(f"{path} 返回错误 {code}: {payload.get('message')}")
        return payload.get("data")

    async def async_get_bind_users(self) -> list[BindUser]:
        """获取绑定户列表（account/getBindUser）。"""
        data = await self._get("account/getBindUser", {"app": ""})
        users: list[BindUser] = []
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict) or item.get("waterID") in (None, ""):
                continue
            users.append(
                BindUser(
                    water_id=str(item["waterID"]),
                    user_name=item.get("userName") or "",
                    meter_addr=item.get("meterAddr") or "",
                    user_type=item.get("userType") or "",
                    bill_type=item.get("billType") or "",
                    branch_id=item.get("branchID") or "",
                )
            )
        return users

    async def async_get_user_cash(self, water_id: str) -> dict[str, Any]:
        """查询欠费（account/getUserCash）。"""
        data = await self._get("account/getUserCash", {"waterID": water_id})
        return data if isinstance(data, dict) else {}

    async def async_get_user_info(self, water_id: str) -> dict[str, Any]:
        """查询用户信息、表读数与阶梯（account/getUserInfo）。"""
        data = await self._get("account/getUserInfo", {"waterID": water_id})
        return data if isinstance(data, dict) else {}

    async def async_get_last_pay(self, water_id: str) -> dict[str, Any]:
        """查询最近一期账单（query/getLastPayMonAnalysis）。"""
        data = await self._get(
            "query/getLastPayMonAnalysis", {"waterID": water_id}
        )
        return data if isinstance(data, dict) else {}

    async def async_get_year_sum(
        self, water_id: str, year: int, month: int
    ) -> dict[str, Any]:
        """查询本年 1 月至 month 月的累计用水与水费（query/getYearSumData）。"""
        last_day = calendar.monthrange(year, month)[1]
        data = await self._get(
            "query/getYearSumData",
            {
                "waterID": water_id,
                "startDate": f"{year}-01-01 00:00:00",
                "endDate": f"{year}-{month:02d}-{last_day:02d} 23:59:59",
            },
        )
        return data if isinstance(data, dict) else {}

    async def async_get_read_flow(self, water_id: str, year: int) -> list[dict]:
        """查询一个自然年的账单明细（query/getReadFlow，type=2，新→旧）。

        跨年查询会返回 code 2016，所以只按单个自然年查询。
        """
        data = await self._get(
            "query/getReadFlow",
            {
                "waterID": water_id,
                "startDate": f"{year}-01-01 00:00:00",
                "endDate": f"{year}-12-31 23:59:59",
                "type": 2,
            },
        )
        return [item for item in data if isinstance(item, dict)] if isinstance(
            data, list
        ) else []

    async def async_fetch_water_data(
        self, user: BindUser, now: datetime
    ) -> WaterData:
        """组合查询一个户号的全部数据。

        欠费与用户信息为必需；最近账单、本年累计、账单明细失败时只记警告。
        """
        water_id = user.water_id
        cash = await self.async_get_user_cash(water_id)
        info = await self.async_get_user_info(water_id)

        data = WaterData(
            total_cash=_to_float(cash.get("userTotalCash")),
            late_cash=_to_float(cash.get("userLateCash")),
            deposit=_to_float(info.get("deposit")),
            meter_reading=_to_float(info.get("wlSum")),
            reading_date=_to_str(info.get("billDate")),
            prices=[
                _to_float(info.get(key))
                for key in ("price", "price2", "price3", "price4")
            ],
            slop_price=_to_float(info.get("slopPrice")),
            tier_step=_to_int(info.get("tierStep")),
            tier_use=_to_float(info.get("tierUse")),
            tier_date=_to_str(info.get("tierDate")),
        )

        try:
            last = await self.async_get_last_pay(water_id)
            data.last_pay_mon = _to_str(last.get("payMon"))
            data.last_bill_use = _to_float(last.get("wUse"))
            data.last_bill_fee = _to_float(last.get("allFee"))
            data.last_bill_jfee = _to_float(last.get("jFee"))
        except HairunAuthError:
            raise
        except HairunApiError as err:
            _LOGGER.warning("查询最近账单失败: %s", err)

        try:
            year_sum = await self.async_get_year_sum(water_id, now.year, now.month)
            data.year_use = _to_float(year_sum.get("wUse"))
            data.year_fee = _to_float(year_sum.get("allFee"))
        except HairunAuthError:
            raise
        except HairunApiError as err:
            _LOGGER.warning("查询本年累计失败: %s", err)

        try:
            flow = await self.async_get_read_flow(water_id, now.year)
            if not flow:
                flow = await self.async_get_read_flow(water_id, now.year - 1)
            data.read_flow = flow
        except HairunAuthError:
            raise
        except HairunApiError as err:
            _LOGGER.warning("查询账单明细失败: %s", err)

        if data.read_flow:
            latest = data.read_flow[0]
            data.current_tier = _to_str(latest.get("currentTier"))
            ranges = latest.get("useWaterQuantityList")
            if isinstance(ranges, list):
                data.tier_ranges = [r for r in ranges if isinstance(r, dict)]
        return data

    async def async_validate(self) -> list[BindUser]:
        """校验 cookie 并返回绑定户列表，用于 config flow。"""
        return await self.async_get_bind_users()


def new_session() -> aiohttp.ClientSession:
    """创建不自动管理 cookie 的会话（cookie 由客户端手动放入请求头）。"""
    return aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())


async def async_validate_cookie(cookie: str) -> list[BindUser]:
    """便捷函数：用 cookie 查询绑定户列表（config flow 校验用）。"""
    session = new_session()
    try:
        client = HairunApiClient(session, cookie)
        async with asyncio.timeout(REQUEST_TIMEOUT * 3):
            return await client.async_validate()
    except TimeoutError as err:
        # 外层总超时抛出的是裸 TimeoutError，按网络错误处理
        raise HairunApiError(f"校验 cookie 超时: {err}") from err
    finally:
        await session.close()
