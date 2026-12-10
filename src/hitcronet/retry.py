"""Opt-in request retry policy for Client and AsyncClient."""

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math


@dataclass(frozen=True)
class RetryConfig:
    """max_retries counts additional attempts, shared across redirect hops.

    Only allowed_methods are replayed. Status exhaustion returns the last
    response; transport exhaustion raises the last error. A response already
    returned to a streaming caller is never replayed.
    """

    max_retries: int = 3
    backoff_factor: float = 0.5
    max_delay: float = 30.0
    allowed_methods: tuple = ("GET", "HEAD", "OPTIONS", "PUT", "DELETE")
    status_codes: tuple = (429, 502, 503, 504)
    respect_retry_after: bool = True

    def __post_init__(self):
        if isinstance(self.max_retries, bool) or not isinstance(self.max_retries, int) or self.max_retries < 0:
            raise ValueError("max_retries must be a non-negative integer")
        for name in ("backoff_factor", "max_delay"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be a finite non-negative number")
        if isinstance(self.allowed_methods, str):
            raise TypeError("allowed_methods must be a collection of method names")
        methods = tuple(self.allowed_methods)
        if any(not isinstance(m, str) or not m.isascii() or not m.isalpha() for m in methods):
            raise ValueError("allowed_methods must contain HTTP method names")
        object.__setattr__(self, "allowed_methods", tuple(m.upper() for m in methods))
        statuses = tuple(self.status_codes)
        if any(isinstance(s, bool) or not isinstance(s, int) or not 400 <= s <= 599 for s in statuses):
            raise ValueError("status_codes must contain HTTP error status codes")
        object.__setattr__(self, "status_codes", statuses)
        if not isinstance(self.respect_retry_after, bool):
            raise TypeError("respect_retry_after must be bool")

    def delay(self, retry_number, retry_after=None):
        if self.respect_retry_after and retry_after:
            try:
                text = retry_after.strip()
                if text.isascii() and text.isdecimal():
                    seconds = float(text)
                else:
                    date = parsedate_to_datetime(text)
                    if date.tzinfo is None:
                        date = date.replace(tzinfo=timezone.utc)
                    seconds = (date - datetime.now(timezone.utc)).total_seconds()
                return min(self.max_delay, max(0.0, seconds))
            except (ValueError, TypeError, OverflowError):
                pass
        # Bound the exponent even for an unusually large configured budget.
        return min(self.max_delay, self.backoff_factor * 2 ** min(retry_number - 1, 60))


def retry_config(value):
    if value is None:
        return RetryConfig(max_retries=0)
    if not isinstance(value, RetryConfig):
        raise TypeError("retry must be a RetryConfig or None")
    return value
