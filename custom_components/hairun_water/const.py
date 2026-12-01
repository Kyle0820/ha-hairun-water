"""Constants for the 青岛海润自来水 (Hairun Water) integration."""
from __future__ import annotations

import re
from datetime import timedelta

DOMAIN = "hairun_water"

# 配置项键名
CONF_COOKIE = "cookie"
CONF_SCAN_INTERVAL_HOURS = "scan_interval_hours"
CONF_WEBHOOK_LOCAL_ONLY = "webhook_local_only"

# 凭证 cookie 名（HttpOnly，由微信 OAuth 回调下发）
COOKIE_NAME = "__Host-DeepTry-WeChat-Bff"

# 默认更新间隔（小时），可在选项中配置
DEFAULT_SCAN_INTERVAL_HOURS = 2
MIN_SCAN_INTERVAL_HOURS = 1
MAX_SCAN_INTERVAL_HOURS = 24

# 接口主机与路径前缀
HOST = "https://yxwx.qdwater.com.cn"
API_PREFIX = "/D4E98BA7-B8C9-4F0E-B1C2-D3E5B5A6B7C8/api/v1/"
FRONTEND_PATH = "/B0C1D2E3-F4A5-4B6C-8D7E-9F0A1B2C3D4E/"

# DeepTry 网关加密参数（JS 中硬编码）
KEY_ID = "gateway_sm2_2026_08"
SM2_PUBLIC_KEY = (
    "04F97D8CB16ABA970AC7AEDE0F22311375C122A3E529EEBCC0F0F84C0CF7C291B1"
    "45B8B0F65ADF2E1B1039B2D75777AC19A5CA1E0F538B0E77C5827FE0A48DE9BB"
)
AUTHORIZATION = "DEEPTRY-WECHAT NONE"
# 前端从 URL 参数 appid 解出的常量，业务参数非空时追加到末尾
APP_ID = "USERAPPIDDISABLED"

# 加密信封的 Content-Type
CONTENT_TYPE_REQUEST = "application/vnd.deeptry.wechat-sm4-gcm+json"
CONTENT_TYPE_RESPONSE = "application/vnd.deeptry.wechat-sm4-gcm-response+json"

# 接口成功标志
RESPONSE_CODE_SUCCESS = 0

# 请求超时（秒）
REQUEST_TIMEOUT = 30

MANUFACTURER = "青岛海润自来水集团有限公司"

DEFAULT_UPDATE_INTERVAL = timedelta(hours=DEFAULT_SCAN_INTERVAL_HOURS)

# webhook：默认允许外网推送；请求体上限（字节）；cookie 值格式
DEFAULT_WEBHOOK_LOCAL_ONLY = False
WEBHOOK_MAX_BODY = 1024
COOKIE_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,128}")

# 协调器数据缓存（.storage/hairun_water.<entry_id>）版本
STORAGE_VERSION = 1
