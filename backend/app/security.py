import base64
import hashlib
import time
from collections import defaultdict, deque

import bcrypt
from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


def _get_fernet() -> Fernet:
    settings = get_settings()
    if settings.pii_encryption_key:
        key = settings.pii_encryption_key.encode()
    else:
        digest = hashlib.sha256(settings.secret_key.encode()).digest()
        key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except ValueError:
        return False


def encrypt_pii(value: str | None) -> str | None:
    if value is None:
        return None
    return _get_fernet().encrypt(value.encode("utf-8")).decode("utf-8")


def decrypt_pii(token: str | None) -> str | None:
    if token is None:
        return None
    try:
        return _get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError):
        return "[encrypted]"


def mask_phone(phone: str | None) -> str:
    if not phone:
        return ""
    if len(phone) <= 4:
        return "****"
    return f"{'*' * (len(phone) - 4)}{phone[-4:]}"


def mask_email(email: str | None) -> str:
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        return f"{local[0]}*@{domain}"
    return f"{local[:2]}***@{domain}"


class InMemoryRateLimiter:
    """Sliding-window rate limiter with optional Redis shared counter backend.

    Uses Redis (`INCR` + `EXPIRE` fixed window per minute) when Redis is enabled &
    connected so multiple API replicas enforce the same limit. Falls back cleanly
    to per-process in-memory sliding window when running locally without Redis.
    """

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, limit: int, window_sec: float = 60.0) -> bool:
        now = time.monotonic()
        dq = self._buckets[key]
        while dq and now - dq[0] > window_sec:
            dq.popleft()
        if len(dq) >= limit:
            return False
        dq.append(now)
        return True

    async def allow_async(self, key: str, limit: int, window_sec: int = 60) -> bool:
        from app.services.redis_store import location_cache

        r = location_cache._redis
        if r is not None:
            try:
                bucket = int(time.time() // max(1, window_sec))
                rkey = f"dispatchlive:rl:{key}:{bucket}"
                count = await r.incr(rkey)
                if count == 1:
                    await r.expire(rkey, max(1, window_sec) + 2)
                return int(count) <= limit
            except Exception:
                pass
        return self.allow(key, limit, float(window_sec))


rate_limiter = InMemoryRateLimiter()
