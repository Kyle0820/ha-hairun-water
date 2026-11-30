"""DeepTry 微信网关加密协议（SM2 + SM3 + SM4-GCM）。

海润自来水微信公众号的业务接口经 DeepTry 网关加密传输：
1. 每次请求随机生成 16 字节 SM4 会话密钥，用网关 SM2 公钥加密（C1C3C2，
   带 04 前缀）得到 wrappedKey；
2. 明文 {"query","body","encryptResponse":true} 用 SM4-GCM 加密，AAD 绑定
   keyId、wrappedKey、requestId、时间戳、原始方法与路径（v2 请求信封）；
3. 响应信封（v1）用同一会话密钥做 SM4-GCM 解密，AAD 绑定 requestId、
   statusCode 与 contentType。

cryptography 不支持 SM2 曲线，SM2 加密在这里用纯 Python 实现；SM3 与
SM4-GCM 使用 cryptography。所有二进制字段均为无填充 Base64Url。
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import secrets
import time
import urllib.parse
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .const import KEY_ID, SM2_PUBLIC_KEY

# 国密 SM2 推荐曲线参数
SM2_P = 0xFFFFFFFEFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF00000000FFFFFFFFFFFFFFFF
SM2_A = 0xFFFFFFFEFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF00000000FFFFFFFFFFFFFFFC
SM2_B = 0x28E9FA9E9D9F5E344D5A9E4BCF6509A7F39789F515AB8F92DDBCBD414D940E93
SM2_N = 0xFFFFFFFEFFFFFFFFFFFFFFFFFFFFFFFF7203DF6B21C6052B53BBF40939D54123
SM2_G = (
    0x32C4AE2C1F1981195F9904466A39C9948FE30BBFF2660BE1715A4589334C74C7,
    0xBC3736A2F4F6779C59BDCEE36B692153D0A9877CC62A474002DF32E52139F0A0,
)

REQUEST_AAD_PREFIX = "DeepTry-WeChat-SM2-SM4-GCM-v2"
RESPONSE_AAD_PREFIX = "DeepTry-WeChat-SM2-SM4-GCM-response-v1"

_GCM_TAG_LEN = 16
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]*$")
_RESPONSE_KEYS = (
    "version",
    "requestId",
    "statusCode",
    "contentType",
    "nonce",
    "ciphertext",
)

Point = tuple[int, int] | None


def b64url_encode(data: bytes) -> str:
    """无填充 Base64Url 编码。"""
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def b64url_decode(text: str) -> bytes:
    """无填充 Base64Url 解码，拒绝非规范输入（含填充、非法字符、多余位）。"""
    if not isinstance(text, str) or not _B64URL_RE.match(text) or len(text) % 4 == 1:
        raise ValueError("非法的 Base64Url 字符串")
    try:
        data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except binascii.Error as err:
        raise ValueError("非法的 Base64Url 字符串") from err
    if b64url_encode(data) != text:
        raise ValueError("非规范的 Base64Url 字符串")
    return data


def sm3(data: bytes) -> bytes:
    """计算 SM3 摘要。"""
    digest = hashes.Hash(hashes.SM3())
    digest.update(data)
    return digest.finalize()


def point_add(p1: Point, p2: Point) -> Point:
    """SM2 曲线上的点加（None 表示无穷远点）。"""
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % SM2_P == 0:
            return None
        lam = (3 * x1 * x1 + SM2_A) * pow(2 * y1, -1, SM2_P) % SM2_P
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, SM2_P) % SM2_P
    x3 = (lam * lam - x1 - x2) % SM2_P
    return x3, (lam * (x1 - x3) - y1) % SM2_P


def point_mul(k: int, point: Point) -> Point:
    """SM2 曲线上的标量乘（double-and-add）。"""
    result: Point = None
    while k:
        if k & 1:
            result = point_add(result, point)
        point = point_add(point, point)
        k >>= 1
    return result


def sm2_kdf(z: bytes, klen: int) -> bytes:
    """SM2 密钥派生函数：SM3(Z ‖ ct32) 串联截断。"""
    out = b""
    counter = 1
    while len(out) < klen:
        out += sm3(z + counter.to_bytes(4, "big"))
        counter += 1
    return out[:klen]


def _parse_public_key(public_key_hex: str) -> tuple[int, int]:
    raw = bytes.fromhex(public_key_hex)
    if len(raw) != 65 or raw[0] != 0x04:
        raise ValueError("SM2 公钥必须是 04 开头的 65 字节非压缩点")
    return int.from_bytes(raw[1:33], "big"), int.from_bytes(raw[33:], "big")


def sm2_encrypt(msg: bytes, public_key_hex: str, *, k: int | None = None) -> bytes:
    """SM2 公钥加密，返回 04 ‖ C1(x,y) ‖ C3 ‖ C2（sm-crypto cipherMode=1）。

    k 为可注入的随机数（仅用于测试）；KDF 输出全零时重新取 k。
    """
    pub = _parse_public_key(public_key_hex)
    while True:
        rand_k = k if k is not None else secrets.randbelow(SM2_N - 1) + 1
        c1 = point_mul(rand_k, SM2_G)
        x2, y2 = point_mul(rand_k, pub)
        x2b, y2b = x2.to_bytes(32, "big"), y2.to_bytes(32, "big")
        t = sm2_kdf(x2b + y2b, len(msg))
        if any(t):
            break
        if k is not None:
            raise ValueError("注入的 k 导致 KDF 输出全零")
    c2 = bytes(a ^ b for a, b in zip(msg, t))
    c3 = sm3(x2b + msg + y2b)
    return b"\x04" + c1[0].to_bytes(32, "big") + c1[1].to_bytes(32, "big") + c3 + c2


def sm4_gcm_encrypt(key: bytes, nonce: bytes, plaintext: bytes, aad: bytes) -> bytes:
    """SM4-GCM 加密，返回密文 ‖ 16 字节 tag。"""
    encryptor = Cipher(algorithms.SM4(key), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(aad)
    ciphertext = encryptor.update(plaintext) + encryptor.finalize()
    return ciphertext + encryptor.tag


def sm4_gcm_decrypt(key: bytes, nonce: bytes, data: bytes, aad: bytes) -> bytes:
    """SM4-GCM 解密（输入为密文 ‖ tag），认证失败抛出 ValueError。"""
    if len(data) < _GCM_TAG_LEN:
        raise ValueError("密文长度不足")
    try:
        decryptor = Cipher(
            algorithms.SM4(key), modes.GCM(nonce, data[-_GCM_TAG_LEN:])
        ).decryptor()
        decryptor.authenticate_additional_data(aad)
        return decryptor.update(data[:-_GCM_TAG_LEN]) + decryptor.finalize()
    except Exception as err:  # noqa: BLE001 - InvalidTag 等统一转为 ValueError
        raise ValueError("SM4-GCM 认证失败") from err


def _encode_component(value: Any) -> str:
    """等价于 JS encodeURIComponent。"""
    return urllib.parse.quote(str(value), safe="-_.!~*'()")


def encode_query(params: dict[str, Any]) -> str:
    """把参数编码为 "?k=v&..."（无参数为空串），按插入顺序。"""
    if not params:
        return ""
    return "?" + "&".join(
        f"{_encode_component(key)}={_encode_component(value)}"
        for key, value in params.items()
    )


def _dumps(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def build_request(
    method: str,
    encoded_path: str,
    query: str,
    body: str | None,
    *,
    sm4_key: bytes | None = None,
    nonce: bytes | None = None,
    request_id: str | None = None,
    timestamp: int | None = None,
    k: int | None = None,
) -> tuple[dict[str, Any], bytes]:
    """构造 v2 请求信封，返回 (信封, SM4 会话密钥)。

    method 为原始方法（GET/POST），encoded_path 为 URL pathname；
    GET 时 query 为 encode_query 的结果、body 为 None，POST 时 query 为 ""、
    body 为请求体 JSON 字符串。可选参数仅用于测试时固定随机量。
    """
    sm4_key = sm4_key if sm4_key is not None else os.urandom(16)
    nonce = nonce if nonce is not None else os.urandom(12)
    request_id = request_id if request_id is not None else b64url_encode(os.urandom(16))
    timestamp = timestamp if timestamp is not None else int(time.time())
    wrapped_key = b64url_encode(sm2_encrypt(sm4_key, SM2_PUBLIC_KEY, k=k))
    aad = (
        f"{REQUEST_AAD_PREFIX}\n{KEY_ID}\n{wrapped_key}\n{request_id}\n"
        f"{timestamp}\n{method}\n{encoded_path}"
    ).encode("utf-8")
    plaintext = _dumps({"query": query, "body": body, "encryptResponse": True})
    ciphertext = sm4_gcm_encrypt(sm4_key, nonce, plaintext.encode("utf-8"), aad)
    envelope = {
        "version": 2,
        "keyId": KEY_ID,
        "requestId": request_id,
        "timestamp": timestamp,
        "nonce": b64url_encode(nonce),
        "wrappedKey": wrapped_key,
        "ciphertext": b64url_encode(ciphertext),
    }
    return envelope, sm4_key


def response_aad(request_id: str, status_code: int, content_type: str) -> bytes:
    """v1 响应信封的 AAD。"""
    return (
        f"{RESPONSE_AAD_PREFIX}\n{request_id}\n{status_code}\n{content_type}"
    ).encode("utf-8")


def decrypt_response(
    envelope: dict[str, Any],
    sm4_key: bytes,
    request_id: str,
    http_status: int,
) -> str:
    """校验并解密 v1 响应信封，返回业务 JSON 文本；校验或认证失败抛 ValueError。"""
    if not isinstance(envelope, dict) or any(key not in envelope for key in _RESPONSE_KEYS):
        raise ValueError("响应信封字段不完整")
    if envelope["version"] != 1:
        raise ValueError(f"不支持的响应信封版本: {envelope['version']}")
    if envelope["requestId"] != request_id:
        raise ValueError("响应 requestId 与请求不一致")
    if envelope["statusCode"] != http_status:
        raise ValueError("响应 statusCode 与 HTTP 状态不一致")
    aad = response_aad(
        envelope["requestId"], envelope["statusCode"], envelope["contentType"]
    )
    plaintext = sm4_gcm_decrypt(
        sm4_key,
        b64url_decode(envelope["nonce"]),
        b64url_decode(envelope["ciphertext"]),
        aad,
    )
    return plaintext.decode("utf-8")
