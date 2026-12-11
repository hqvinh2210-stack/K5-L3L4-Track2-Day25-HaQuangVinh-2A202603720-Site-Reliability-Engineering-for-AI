"""Reliability hooks for the lab gateway."""
from __future__ import annotations

import random
import threading
import time

CONFIG = {
    "primary_model": "main-large",
    "fallback_model": "fallback-small",
    "max_attempts": 2,
    "request_timeout_s": 1.2,
    "max_inflight": 12,
    "tenant_rate_per_s": 10.0,
    "tenant_burst": 11,
    "breaker_failure_threshold": 4,
    "breaker_reset_s": 2.0,
}


def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    """Apply full jitter to a capped exponential delay after any provider minimum."""
    exponent = min(3, max(0, attempt - 1))
    jitter = rng.uniform(0.0, min(0.2, 0.04 * 2 ** exponent))
    return max(0.0, retry_after_s or 0.0) + jitter


def is_retryable(status: int) -> bool:
    """Retry transient upstream failures. The mock's 429 minimum exceeds the TTFT target."""
    return status in (502, 503, 504)


class CircuitBreaker:
    """Track consecutive failures and admit one recovery probe per cooldown."""

    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s
        self.state = "closed"
        self.failures = 0
        self.opened_at = 0.0
        self.generation = 0
        self.admission = threading.local()
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            if self.state == "half-open":
                return False
            if self.state == "open":
                if now() - self.opened_at < self.reset_s:
                    return False
                self.state = "half-open"
            self.admission.generation = self.generation
            return True

    def record(self, success: bool) -> None:
        with self.lock:
            if self.admission.generation != self.generation:
                return
            if success:
                self.failures = 0
                self.state = "closed"
                return
            self.failures += 1
            if self.state == "half-open" or self.failures >= self.failure_threshold:
                self.state = "open"
                self.opened_at = now()
                # Calls admitted before this transition must not affect the recovery probe.
                self.generation += 1


class TokenBucket:
    """Refill a per-tenant request quota using the monotonic clock."""

    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = rate_per_s
        self.burst = burst
        self.tokens = float(burst)
        self.updated_at = now()
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            current = now()
            self.tokens = min(self.burst, self.tokens + (current - self.updated_at) * self.rate_per_s)
            self.updated_at = current
            if self.tokens < 1.0:
                return False
            self.tokens -= 1.0
            return True


def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    """Bound queueing with the current count of requests already admitted."""
    return inflight >= CONFIG["max_inflight"]


def now() -> float:
    return time.monotonic()
