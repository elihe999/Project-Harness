"""设置里少数几项不该以明文出现在数据库里（目前只有 Todoist 的 API token）。

密文自带标记，读的时候按标记分派，所以旧库里已经存着的明文照样能读（下次保存时自动变成密文）：

``enc:v1:``
    AES-256-GCM。密钥是**数据库同目录**的 ``secret.key``：32 字节随机数，第一次保存时才生成，
    之后只读。想让另一台机器也能解开，把 ``secret.key`` 一起拷过去即可；也可以用环境变量
    ``PROJECT_HARNESS_KEY`` 顶掉文件（64 位 hex，或任意口令——口令会先过一遍 SHA-256）。

``enc:dpapi:``
    Windows DPAPI（绑定当前 Windows 账户），只在没装 ``cryptography`` 时用：密钥由系统托管、
    不落到磁盘上。非 Windows 又没装 ``cryptography`` 时直接报错，**不会退化成明文保存**。

AES-GCM 自带完整性校验：密文被改过、或者换了密钥，解出来是 :class:`SecretError`，不是一段乱码。
"""

from __future__ import annotations

import base64
import hashlib
import os
import sys
from pathlib import Path
from typing import Dict

PREFIX_AES = "enc:v1:"
PREFIX_DPAPI = "enc:dpapi:"

#: 要加密落库的设置项。新增机密项时加到这里，``storage.Store`` 会自动按它加解密。
SECRET_KEYS = frozenset({"todoist_token", "zentao_password"})

KEY_ENV = "PROJECT_HARNESS_KEY"  # 直接给密钥：64 位 hex，或任意口令（取 SHA-256）
KEY_FILE_ENV = "PROJECT_HARNESS_KEY_FILE"  # 换掉密钥文件的位置
KEY_FILE_NAME = "secret.key"

try:  # 首选：AES-256-GCM
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    HAS_AES = True
except Exception:  # pragma: no cover - 取决于运行环境
    AESGCM = None  # type: ignore[assignment]
    HAS_AES = False


class SecretError(Exception):
    """加解密失败：没装加密后端、密钥不对、密文被改过……"""


_keys: Dict[str, bytes] = {}
_last_error = ""


def is_sealed(value) -> bool:
    """这个值是不是我们写的密文。"""
    text = "" if value is None else str(value)
    return text.startswith(PREFIX_AES) or text.startswith(PREFIX_DPAPI)


def method() -> str:
    """当前用哪套加密：``aes`` / ``dpapi`` / ``none``（后者表示连 token 都存不了）。"""
    if HAS_AES:
        return "aes"
    if sys.platform == "win32":
        return "dpapi"
    return "none"


def last_error() -> str:
    """最近一次解密失败的原因（成功则为空串）。界面拿它解释“token 怎么没了”。"""
    return _last_error


def key_path(db_path) -> Path:
    """密钥文件的位置：默认和数据库同目录，可用 PROJECT_HARNESS_KEY_FILE 改。"""
    override = os.environ.get(KEY_FILE_ENV, "").strip()
    if override:
        return Path(override)
    return Path(db_path).parent / KEY_FILE_NAME


def load_key(db_path) -> bytes:
    """取 32 字节密钥：环境变量优先，其次密钥文件，都没有就生成一个。"""
    override = os.environ.get(KEY_ENV, "").strip()
    if override:
        return _key_from_text(override)
    path = key_path(db_path)
    cached = _keys.get(str(path))
    if cached:
        return cached
    if path.exists():
        raw = path.read_bytes()
        if len(raw) != 32:
            raise SecretError(f"密钥文件长度不对（应为 32 字节）：{path}")
        key = raw
    else:
        key = os.urandom(32)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(key)
        _restrict(path)
    _keys[str(path)] = key
    return key


def _key_from_text(text: str) -> bytes:
    if len(text) == 64:
        try:
            return bytes.fromhex(text)
        except ValueError:
            pass
    return hashlib.sha256(text.encode("utf-8")).digest()


def _restrict(path: Path) -> None:
    """POSIX 上收成 600；Windows 靠用户目录的继承 ACL，不额外处理。"""
    if os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def seal(text, db_path) -> str:
    """把明文变成密文；空值原样返回（表示清除这一项）。"""
    value = "" if text is None else str(text)
    if not value:
        return ""
    if HAS_AES:
        key = load_key(db_path)
        nonce = os.urandom(12)
        blob = AESGCM(key).encrypt(nonce, value.encode("utf-8"), None)
        return PREFIX_AES + base64.urlsafe_b64encode(nonce + blob).decode("ascii")
    if sys.platform == "win32":
        return PREFIX_DPAPI + base64.b64encode(_dpapi(value.encode("utf-8"))).decode("ascii")
    raise SecretError("没有可用的加密后端，先装一下 cryptography（pip install cryptography）")


def open_secret(value, db_path) -> str:
    """把密文还原成明文；不是密文就原样返回（兼容旧库里的明文）。"""
    global _last_error
    text = "" if value is None else str(value)
    if not is_sealed(text):
        return text
    try:
        plain = _unseal(text, db_path)
    except SecretError as exc:
        _last_error = str(exc)
        raise
    _last_error = ""
    return plain


def _unseal(text: str, db_path) -> str:
    if text.startswith(PREFIX_AES):
        if not HAS_AES:
            raise SecretError("这条是 AES 密文，当前环境没有 cryptography，解不开")
        raw = base64.urlsafe_b64decode(text[len(PREFIX_AES):].encode("ascii"))
        nonce, blob = raw[:12], raw[12:]
        try:
            return AESGCM(load_key(db_path)).decrypt(nonce, blob, None).decode("utf-8")
        except Exception as exc:
            raise SecretError(f"解不开这条密文：{exc}") from exc
    if sys.platform != "win32":
        raise SecretError("这条是 Windows DPAPI 密文，当前系统解不开")
    raw = base64.b64decode(text[len(PREFIX_DPAPI):].encode("ascii"))
    return _dpapi(raw, unprotect=True).decode("utf-8")


def _dpapi(data: bytes, unprotect: bool = False) -> bytes:
    """Windows DPAPI：绑定当前账户，不需要我们自己保管密钥。"""
    if sys.platform != "win32":  # pragma: no cover - 只在非 Windows 上走到
        raise SecretError("DPAPI 只在 Windows 上可用")
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in = DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    blob_out = DataBlob()
    func = ctypes.windll.crypt32.CryptUnprotectData if unprotect else ctypes.windll.crypt32.CryptProtectData
    if not func(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise SecretError("DPAPI 调用失败")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)
