"""Limit repeated failed logins for one email from one client address.

The counts live in this process only: they reset on restart and are not shared
between several server processes.
"""

import time

from app.core.config import settings

MAX_TRACKED_KEYS = 10_000

_attempts: dict[tuple[str, str], list[float]] = {}


def register_attempt(key: tuple[str, str]) -> int:
    """Count one login attempt. Return 0 if allowed, else the seconds to wait.

    The attempt is counted before the password is checked, so requests sent at
    the same moment cannot all get past the limit. A successful login clears it.
    """
    now = time.monotonic()
    window = settings.LOGIN_WINDOW_SECONDS
    recent = [t for t in _attempts.pop(key, []) if now - t < window]
    if len(recent) >= settings.LOGIN_MAX_ATTEMPTS:
        _attempts[key] = recent
        return int(window - (now - recent[0])) + 1
    if len(_attempts) >= MAX_TRACKED_KEYS:
        _attempts.pop(next(iter(_attempts)))  # drop the least recently used key
    _attempts[key] = [*recent, now]
    return 0


def clear_attempts(key: tuple[str, str]) -> None:
    _attempts.pop(key, None)


def reset() -> None:
    _attempts.clear()
