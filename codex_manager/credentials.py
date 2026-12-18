"""Login credential validation, local TOTP generation, and Windows DPAPI protection."""

import base64
import binascii
import hashlib
import hmac
import re
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

import pywintypes
import win32crypt


class CredentialError(Exception):
    """A sanitized credential storage error safe to show in the UI."""


@dataclass(frozen=True)
class LoginSecret:
    """An imported password and TOTP secret. Neither value appears in repr."""

    password: str = field(repr=False)
    totp: str = field(repr=False)


_ALGORITHMS = {
    "SHA1": hashlib.sha1,
    "SHA256": hashlib.sha256,
    "SHA512": hashlib.sha512,
}
_ENTROPY_PREFIX = b"CodexManager/login-credential/v1/"


def _base32_secret(value: str) -> tuple[bytes, str]:
    compact = re.sub(r"[\s-]+", "", value.strip()).upper().rstrip("=")
    if (
        len(compact) < 16
        or len(compact) % 8 in {1, 3, 6}
        or re.search(r"[^A-Z2-7]", compact)
    ):
        raise ValueError("invalid base32 secret")
    padded = compact + "=" * ((-len(compact)) % 8)
    try:
        key = base64.b32decode(padded, casefold=False)
    except (binascii.Error, ValueError):
        raise ValueError("invalid base32 secret") from None
    if not key:
        raise ValueError("empty TOTP secret")
    return key, compact


def _parameters(value: str):
    raw = value.strip()
    if raw.lower().startswith("otpauth://"):
        try:
            parts = urlsplit(raw)
            query = parse_qs(parts.query, keep_blank_values=True)
        except ValueError:
            raise ValueError("invalid TOTP URI") from None
        if parts.scheme.lower() != "otpauth" or parts.netloc.lower() != "totp":
            raise ValueError("only TOTP authenticator URIs are supported")
        secret = query.get("secret", [""])[0]
        digits_text = query.get("digits", ["6"])[0]
        period_text = query.get("period", ["30"])[0]
        algorithm = query.get("algorithm", ["SHA1"])[0].strip().upper().replace("-", "")
        if (
            not digits_text.isascii()
            or not digits_text.isdigit()
            or int(digits_text) not in {6, 7, 8}
        ):
            raise ValueError("invalid TOTP digits")
        if (
            not period_text.isascii()
            or not period_text.isdigit()
            or not 1 <= int(period_text) <= 300
        ):
            raise ValueError("invalid TOTP period")
        digits, period = int(digits_text), int(period_text)
        if algorithm not in _ALGORITHMS:
            raise ValueError("invalid TOTP algorithm")
        key, compact = _base32_secret(secret)
        return key, compact, digits, period, algorithm
    key, compact = _base32_secret(raw)
    return key, compact, 6, 30, "SHA1"


def normalize_totp(value: str) -> str:
    """Validate a Base32 secret or otpauth TOTP URI and return a canonical value."""
    key, compact, digits, period, algorithm = _parameters(value)
    if not key or not compact:
        raise ValueError("empty TOTP secret")
    raw = value.strip()
    if raw.lower().startswith("otpauth://"):
        return f"otpauth://totp/?secret={compact}&digits={digits}&period={period}&algorithm={algorithm}"
    return compact


def totp_code(secret: str, at: float | None = None) -> str:
    """Generate the current RFC 6238 code locally from a Base32 secret or otpauth URI."""
    key, _, digits, period, algorithm = _parameters(secret)
    seconds = time.time() if at is None else at
    counter = int(seconds // period)
    if counter < 0:
        raise ValueError("invalid TOTP time")
    digest = hmac.new(key, counter.to_bytes(8, "big"), _ALGORITHMS[algorithm]).digest()
    offset = digest[-1] & 0x0F
    binary = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return str(binary % (10**digits)).zfill(digits)


def _entropy(normalized_email: str, kind: str) -> bytes:
    return _ENTROPY_PREFIX + kind.encode("ascii") + b"/" + normalized_email.encode("utf-8")


def protect(value: str, normalized_email: str, kind: str) -> bytes:
    """Encrypt one credential value for this Windows user and normalized account email."""
    try:
        return win32crypt.CryptProtectData(
            value.encode("utf-8"),
            "CodexManager login credential",
            _entropy(normalized_email, kind),
            None,
            None,
            0,
        )
    except (pywintypes.error, TypeError, ValueError):
        raise CredentialError("无法使用 Windows 加密保存登录凭据，请重试。") from None


def unprotect(blob: bytes, normalized_email: str, kind: str) -> str:
    """Decrypt one credential value, with a sanitized error for unusable records."""
    try:
        _, raw = win32crypt.CryptUnprotectData(
            blob, _entropy(normalized_email, kind), None, None, 0
        )
        return raw.decode("utf-8")
    except (pywintypes.error, TypeError, ValueError, UnicodeDecodeError):
        raise CredentialError(
            "无法解密已保存的登录凭据，请重新导入该账号的密码和 2FA 密钥。"
        ) from None
