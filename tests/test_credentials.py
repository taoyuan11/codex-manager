"""Local TOTP generation and Windows DPAPI checks; uses synthetic secrets only."""

from uuid import uuid4

import pytest

from codex_manager.credentials import (
    CredentialError,
    LoginSecret,
    normalize_totp,
    protect,
    totp_code,
    unprotect,
)

RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"


@pytest.mark.parametrize(
    ("at", "expected"),
    [
        (59, "94287082"),
        (1111111109, "07081804"),
        (1111111111, "14050471"),
        (1234567890, "89005924"),
        (2000000000, "69279037"),
        (20000000000, "65353130"),
    ],
)
def test_totp_sha1_rfc_6238_vectors(at, expected):
    uri = f"otpauth://totp/synthetic?secret={RFC_SECRET}&digits=8"
    assert totp_code(uri, at) == expected
    assert totp_code(RFC_SECRET, at) == expected[-6:]


def test_totp_normalization_and_uri_parameters():
    assert normalize_totp("jbsw y3dp-ehpk3pxp") == "JBSWY3DPEHPK3PXP"
    uri = (
        "otpauth://totp/Synthetic:user@example.test?secret=jbswy3dpehpk3pxp"
        "&issuer=Synthetic&digits=8&period=60&algorithm=SHA-256"
    )
    canonical = normalize_totp(uri)
    assert canonical == (
        "otpauth://totp/?secret=JBSWY3DPEHPK3PXP&digits=8&period=60&algorithm=SHA256"
    )
    assert normalize_totp(canonical) == canonical
    assert len(totp_code(canonical, 1234567890)) == 8
    with pytest.raises(ValueError):
        normalize_totp("otpauth://hotp/synthetic?secret=" + RFC_SECRET)
    with pytest.raises(ValueError):
        normalize_totp(RFC_SECRET + "&digits=9")


@pytest.mark.parametrize(
    "value",
    ["", "short", "not base32!", "ABC1", "AAAAAAAA", "JBSWY3DPEHPK3PX!"],
)
def test_invalid_totp_secrets_are_rejected(value):
    with pytest.raises(ValueError):
        normalize_totp(value)


def test_login_secret_repr_does_not_expose_values():
    secret = LoginSecret("synthetic-password", "JBSWY3DPEHPK3PXP")
    assert "synthetic-password" not in repr(secret)
    assert "JBSWY3DPEHPK3PXP" not in str(secret)


def test_dpapi_roundtrip_is_bound_to_email_and_kind():
    email = f"{uuid4().hex}@example.test"
    password_blob = protect("synthetic-password", email, "password")
    totp_blob = protect("JBSWY3DPEHPK3PXP", email, "totp")
    assert b"synthetic-password" not in password_blob
    assert b"JBSWY3DPEHPK3PXP" not in totp_blob
    assert unprotect(password_blob, email, "password") == "synthetic-password"
    assert unprotect(totp_blob, email, "totp") == "JBSWY3DPEHPK3PXP"
    with pytest.raises(CredentialError):
        unprotect(password_blob, f"{uuid4().hex}@example.test", "password")
    with pytest.raises(CredentialError):
        unprotect(password_blob, email, "totp")
    with pytest.raises(CredentialError):
        unprotect(b"not-a-dpapi-blob", email, "password")
