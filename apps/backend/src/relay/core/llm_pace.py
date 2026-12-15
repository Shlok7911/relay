"""Shared pacing and bounded retries for model requests.

The minimum delay, backoff, and retry budget come from server settings.
Nothing here is specific to one model, and nothing here is sent to the client.
"""

import random
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable

from relay.core.config import Settings

_lock = threading.Lock()
_next_allowed = 0.0


def reset_model_pacing() -> None:
    """Clear the inter-request gap. Tests use this so cases do not leak waits."""

    global _next_allowed
    with _lock:
        _next_allowed = 0.0


def before_model_request(
    settings: Settings,
    *,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
) -> None:
    """Wait until the configured minimum gap since the previous model request."""

    global _next_allowed
    interval = max(0.0, float(settings.llm_min_interval_seconds))
    if interval <= 0:
        return
    with _lock:
        current = now()
        wait = _next_allowed - current
        scheduled = current if wait <= 0 else _next_allowed
        _next_allowed = scheduled + interval
    if wait > 0:
        sleep(wait)


def retry_delay_seconds(
    settings: Settings,
    exc: BaseException,
    attempt: int,
    started: float,
    *,
    now: Callable[[], float] = time.monotonic,
    jitter: Callable[[], float] | None = None,
) -> float | None:
    """Seconds to wait before another try, or None when the retry budget is spent.

    ``attempt`` is the 1-based index of the try that just failed.
    A Retry-After header is honored only when it still fits in the budget.
    """

    elapsed = max(0.0, now() - started)
    remaining = float(settings.llm_retry_budget_seconds) - elapsed
    if remaining <= 0:
        return None
    header = retry_after_seconds(exc)
    if header is not None:
        wait = max(0.0, header)
    else:
        base = float(settings.llm_backoff_base_seconds)
        cap = float(settings.llm_backoff_cap_seconds)
        growth = base * (2 ** max(0, attempt - 1))
        noise = jitter() if jitter is not None else random.random() * base * 0.25
        if noise < 0:
            noise = 0.0
        wait = min(cap, growth + min(noise, base * 0.25))
    if wait > remaining:
        return None
    return wait


def retry_after_seconds(exc: BaseException) -> float | None:
    """Parse a Retry-After header as delta-seconds. HTTP-dates are accepted."""

    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    if headers is None:
        headers = getattr(exc, "headers", None)
    if not headers or not hasattr(headers, "get"):
        return None
    raw = headers.get("retry-after")
    if raw is None:
        raw = headers.get("Retry-After")
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    try:
        moment = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (moment - datetime.now(timezone.utc)).total_seconds()
