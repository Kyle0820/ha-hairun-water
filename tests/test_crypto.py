"""DeepTry 网关加密协议单元测试。

不依赖 Home Assistant，仅测试 const 与 crypto 模块。
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import types
from pathlib import Path

import pytest

_PKG_DIR = (
    Path(__file__).resolve().parent.parent / "custom_components" / "hairun_water"
)

# 构造一个仅含 const + crypto 的轻量包命名空间，避免触发包 __init__
# 对 homeassistant 的导入（测试环境无需安装 HA）。
_pkg = types.ModuleType("_hr_pkg")
_pkg.__path__ = [str(_PKG_DIR)]
sys.modules["_hr_pkg"] = _pkg


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        f"_hr_pkg.{name}", _PKG_DIR / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"_hr_pkg.{name}"] = module
    spec.loader.exec_module(module)
    return module


const = _load("const")
crypto = _load("crypto")

FIXTURE = json.loads(
    (Path(__file__).resolve().parent / "fixture_envelopes.json").read_text()
)
AUTH_CODE_PATH = "/D4E98BA7-B8C9-4F0E-B1C2-D3E5B5A6B7C8/api/v1/query/authCode"

# 测试用 SM2 私钥（任意取值，仅用于 roundtrip）
TEST_PRIVATE_KEY = 0x3945208F7B2144B13F36E38AC6D39F95889393692860B51A42FB81EF4DF7C5B8


def _assert_no_privacy(text: str) -> None:
    # 用数字边界，避免误中毫秒时间戳
    assert not re.search(r"(?<!\d)1[3-9]\d{9}(?!\d)", text)  # 手机号
    assert not re.search(r"(?<!\d)\d{17}[\dXx](?!\d)", text)  # 身份证


def _sm2_decrypt(data: bytes, private_key: int) -> bytes:
    """最小 SM2 解密（C1C3C2），借用 crypto 的点乘。"""
    assert data[0] == 0x04
    c1 = (int.from_bytes(data[1:33], "big"), int.from_bytes(data[33:65], "big"))
    c3, c2 = data[65:97], data[97:]
    x2, y2 = crypto.point_mul(private_key, c1)
    x2b, y2b = x2.to_bytes(32, "big"), y2.to_bytes(32, "big")
    t = crypto.sm2_kdf(x2b + y2b, len(c2))
    msg = bytes(a ^ b for a, b in zip(c2, t))
    assert crypto.sm3(x2b + msg + y2b) == c3
    return msg


def _on_curve(x: int, y: int) -> bool:
    p = crypto.SM2_P
    return (y * y - (x * x * x + crypto.SM2_A * x + crypto.SM2_B)) % p == 0


def _request_aad(envelope: dict, method: str, path: str) -> bytes:
    return (
        f"DeepTry-WeChat-SM2-SM4-GCM-v2\n{envelope['keyId']}\n"
        f"{envelope['wrappedKey']}\n{envelope['requestId']}\n"
        f"{envelope['timestamp']}\n{method}\n{path}"
    ).encode()


def test_rfc8998_sm4_gcm_vector() -> None:
    """(a) RFC 8998 A.1 SM4-GCM 测试向量。"""
    key = bytes.fromhex("0123456789ABCDEFFEDCBA9876543210")
    nonce = bytes.fromhex("00001234567800000000ABCD")
    aad = bytes.fromhex("FEEDFACEDEADBEEFFEEDFACEDEADBEEFABADDAD2")
    plaintext = bytes.fromhex(
        "AAAAAAAAAAAAAAAABBBBBBBBBBBBBBBBCCCCCCCCCCCCCCCCDDDDDDDDDDDDDDDD"
        "EEEEEEEEEEEEEEEEFFFFFFFFFFFFFFFFEEEEEEEEEEEEEEEEAAAAAAAAAAAAAAAA"
    )
    expected = bytes.fromhex(
        "17F399F08C67D5EE19D0DC9969C4BB7D5FD46FD3756489069157B282BB200735"
        "D82710CA5C22F0CCFA7CBF93D496AC15A56834CBCF98C397B4024A2691233B8D"
        "83DE3541E4C2B58177E065A9BF7B62EC"
    )
    assert crypto.sm4_gcm_encrypt(key, nonce, plaintext, aad) == expected
    assert crypto.sm4_gcm_decrypt(key, nonce, expected, aad) == plaintext


def test_sm3_abc() -> None:
    """(b) SM3("abc") 标准结果。"""
    assert crypto.sm3(b"abc").hex() == (
        "66c7f0f462eeedd9d1f2d46bdc10e4e24167c4875cf2f7a2297da02b8f4ba8e0"
    )


def test_sm2_roundtrip() -> None:
    """(c) 用测试私钥做 SM2 加解密 roundtrip（C1C3C2）。"""
    pub = crypto.point_mul(TEST_PRIVATE_KEY, crypto.SM2_G)
    pub_hex = "04" + pub[0].to_bytes(32, "big").hex() + pub[1].to_bytes(32, "big").hex()
    msg = bytes(range(16))
    cipher = crypto.sm2_encrypt(msg, pub_hex)
    assert len(cipher) == 1 + 64 + 32 + len(msg)
    assert _sm2_decrypt(cipher, TEST_PRIVATE_KEY) == msg
    # 注入 k 时结果确定
    fixed = crypto.sm2_encrypt(msg, pub_hex, k=12345)
    assert fixed == crypto.sm2_encrypt(msg, pub_hex, k=12345)
    assert _sm2_decrypt(fixed, TEST_PRIVATE_KEY) == msg


def test_gateway_public_key_on_curve() -> None:
    raw = bytes.fromhex(const.SM2_PUBLIC_KEY)
    assert len(raw) == 65 and raw[0] == 0x04
    assert _on_curve(int.from_bytes(raw[1:33], "big"), int.from_bytes(raw[33:], "big"))


def test_har_request_envelope_structure() -> None:
    """(d) HAR 请求信封：wrappedKey 113 字节、C1 在曲线上、明文 47 字节。"""
    env = FIXTURE["har_request"]
    wrapped = crypto.b64url_decode(env["wrappedKey"])
    assert len(wrapped) == 113
    assert wrapped[0] == 0x04
    assert _on_curve(
        int.from_bytes(wrapped[1:33], "big"), int.from_bytes(wrapped[33:65], "big")
    )
    assert len(crypto.b64url_decode(env["ciphertext"])) - 16 == 47
    assert len(crypto.b64url_decode(env["nonce"])) == 12
    assert len(crypto.b64url_decode(env["requestId"])) == 16


def test_build_request_matches_har() -> None:
    """(e) 构造的 authCode 信封与 HAR 键序、keyId、密文长度一致。"""
    har = FIXTURE["har_request"]
    env, key = crypto.build_request("GET", AUTH_CODE_PATH, "", None)
    assert list(env.keys()) == list(har.keys())
    assert env["version"] == har["version"] == 2
    assert env["keyId"] == har["keyId"] == const.KEY_ID
    assert len(env["ciphertext"]) == len(har["ciphertext"])
    assert len(env["wrappedKey"]) == len(har["wrappedKey"])
    assert len(key) == 16


def test_bind_user_plaintext_length() -> None:
    """(f) getBindUser 的明文长度与 HAR 实测值 76 一致。"""
    query = crypto.encode_query({"app": "", "appID": const.APP_ID})
    env, _ = crypto.build_request(
        "GET",
        "/D4E98BA7-B8C9-4F0E-B1C2-D3E5B5A6B7C8/api/v1/account/getBindUser",
        query,
        None,
    )
    assert len(crypto.b64url_decode(env["ciphertext"])) - 16 == 76


def test_request_decrypts_with_aad() -> None:
    """(g) 用固定密钥构造请求，再按 AAD 规则解密。"""
    key = bytes(range(16))
    nonce = bytes(range(12))
    query = crypto.encode_query({"waterID": "1", "appID": const.APP_ID})
    env, used_key = crypto.build_request(
        "GET",
        AUTH_CODE_PATH,
        query,
        None,
        sm4_key=key,
        nonce=nonce,
        request_id="rid",
        timestamp=1700000000,
        k=7,
    )
    assert used_key == key
    assert env["requestId"] == "rid" and env["timestamp"] == 1700000000
    plaintext = crypto.sm4_gcm_decrypt(
        key,
        crypto.b64url_decode(env["nonce"]),
        crypto.b64url_decode(env["ciphertext"]),
        _request_aad(env, "GET", AUTH_CODE_PATH),
    )
    payload = json.loads(plaintext)
    assert list(payload.keys()) == ["query", "body", "encryptResponse"]
    assert payload == {"query": query, "body": None, "encryptResponse": True}
    assert plaintext == (
        '{"query":"' + query + '","body":null,"encryptResponse":true}'
    ).encode()


def test_decrypt_live_response() -> None:
    """(h) 解密实时抓取的 authCode 响应。"""
    live = FIXTURE["live_response"]
    env = live["envelope"]
    text = crypto.decrypt_response(
        env, bytes.fromhex(live["sm4_key_hex"]), env["requestId"], env["statusCode"]
    )
    payload = json.loads(text)
    assert payload["code"] == 0
    assert re.fullmatch(r"\d{4}", payload["data"]["authCode"])
    _assert_no_privacy(text)


def test_tampered_response_rejected() -> None:
    """(i) 篡改 ciphertext、requestId 或 statusCode 时抛异常。"""
    live = FIXTURE["live_response"]
    env = live["envelope"]
    key = bytes.fromhex(live["sm4_key_hex"])

    raw = bytearray(crypto.b64url_decode(env["ciphertext"]))
    raw[0] ^= 0x01
    tampered = {**env, "ciphertext": crypto.b64url_encode(bytes(raw))}
    with pytest.raises(ValueError):
        crypto.decrypt_response(tampered, key, env["requestId"], env["statusCode"])

    with pytest.raises(ValueError):
        crypto.decrypt_response(env, key, "other-request-id", env["statusCode"])

    forged = {**env, "requestId": "other-request-id"}
    with pytest.raises(ValueError):
        crypto.decrypt_response(forged, key, "other-request-id", env["statusCode"])

    with pytest.raises(ValueError):
        crypto.decrypt_response(env, key, env["requestId"], 500)

    missing = {k: v for k, v in env.items() if k != "contentType"}
    with pytest.raises(ValueError):
        crypto.decrypt_response(missing, key, env["requestId"], env["statusCode"])


def test_encode_query_matches_encode_uri_component() -> None:
    """(j) 空格编码为 %20、冒号编码为 %3A。"""
    query = crypto.encode_query({"startDate": "2026-01-01 00:00:00"})
    assert query == "?startDate=2026-01-01%2000%3A00%3A00"
    assert "%20" in query and "%3A" in query
    assert crypto.encode_query({}) == ""
    assert crypto.encode_query({"a": "-_.!~*'()"}) == "?a=-_.!~*'()"


def test_b64url_rejects_non_canonical() -> None:
    assert crypto.b64url_decode(crypto.b64url_encode(b"\xff\xfe")) == b"\xff\xfe"
    for bad in ("AA==", "A+/B", "A", "AB"):
        with pytest.raises(ValueError):
            crypto.b64url_decode(bad)
