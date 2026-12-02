from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import compare_digest, token_urlsafe

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException

from app.models import LoginSession

SESSION_TTL = timedelta(hours=12)
passwords = PasswordHasher()
# Perform password verification even when the login does not exist.
dummy_hash = passwords.hash(token_urlsafe(32))


def token_hash(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def valid_password(password: str, encoded: str) -> bool:
    if len(password) > 256:
        return False
    try:
        return passwords.verify(encoded, password)
    except VerificationError:
        return False


def new_session(db, user_id: int) -> str:
    token = token_urlsafe(32)
    db.add(LoginSession(
        token_hash=token_hash(token),
        user_id=user_id,
        csrf_token=token_urlsafe(32),
        expires_at=datetime.now(UTC) + SESSION_TTL,
    ))
    return token


def check_csrf(expected: str, submitted: str) -> None:
    if not expected or not compare_digest(expected.encode(), submitted.encode()):
        raise HTTPException(403, "Invalid form token. Reload the page and try again.")
