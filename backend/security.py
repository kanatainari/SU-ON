"""Password storage and JWT signing configuration."""

from hmac import compare_digest
import re

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError


PASSWORD_HASHER = PasswordHasher(type=Type.ID)
ARGON2ID_PREFIX = "$argon2id$"


def jwt_signing_key(value: str | None) -> bytes:
    if value and re.fullmatch(r"[0-9a-fA-F]{64}", value):
        key = bytes.fromhex(value)
        if len(set(key)) >= 16:
            return key
    raise RuntimeError("SUON_JWT_SECRET must be a randomly generated 32-byte hex key")


def hash_password(password: str) -> str:
    return PASSWORD_HASHER.hash(password)


def check_password(stored: str, password: str) -> tuple[bool, bool]:
    """Return whether authentication succeeded and whether storage needs upgrading."""
    if stored.startswith(ARGON2ID_PREFIX):
        try:
            PASSWORD_HASHER.verify(stored, password)
        except (InvalidHashError, VerificationError):
            return False, False
        return True, PASSWORD_HASHER.check_needs_rehash(stored)
    if stored and not stored.startswith("$argon2"):
        matches = compare_digest(stored.encode("utf-8"), password.encode("utf-8"))
        return matches, matches
    return False, False
