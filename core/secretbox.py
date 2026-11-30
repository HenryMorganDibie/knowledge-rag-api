"""Authenticated encryption for secrets stored in the database (Fernet: AES-128-CBC + HMAC-SHA256)."""

import base64
import json
from functools import lru_cache
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from core.config import settings


@lru_cache(maxsize=4)
def _fernet(explicit: str, secret: str) -> Fernet:
    if explicit:
        return Fernet(explicit.encode())
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"warrant-v1", info=b"secretbox").derive(secret.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def _box() -> Fernet:
    return _fernet(settings.SECRETS_ENCRYPTION_KEY.strip(), settings.SECRET_KEY)


def encrypt(value: Any) -> str:
    return _box().encrypt(json.dumps(value).encode()).decode()


def decrypt(token: str) -> Any:
    try:
        return json.loads(_box().decrypt(token.encode()))
    except InvalidToken as e:
        raise ValueError("stored secret cannot be decrypted (was SECRET_KEY or SECRETS_ENCRYPTION_KEY changed?)") from e
