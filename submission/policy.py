"""Signal-driven reliability hooks; standard library only."""
from __future__ import annotations
import random
import threading
import time

CONFIG = {
    "primary_model": "main-large", "fallback_model": "fallback-small",
    "max_attempts": 2, "request_timeout_s": 0.6, "max_inflight": 12,
    "tenant_rate_per_s": 8.0, "tenant_burst": 24,
    "breaker_failure_threshold": 3, "breaker_reset_s": 2.0,
}

def backoff_delay(attempt: int, retry_after_s: float | None, rng: random.Random) -> float:
    """Full jitter; retry-after is a minimum, never truncated."""
    ceiling = min(0.2, 0.025 * 2 ** min(max(attempt - 1, 0), 8))
    return max(0.0, retry_after_s or 0.0) + rng.uniform(0.0, ceiling)

def is_retryable(status: int) -> bool:
    # A per-key quota also constrains fallback; repeated 429 calls add load.
    return status in (502, 503, 504)

class CircuitBreaker:
    def __init__(self, failure_threshold: int, reset_s: float):
        self.failure_threshold = failure_threshold
        self.reset_s = reset_s
        self.state = "closed"
        self.failures = 0
        self.opened_at = 0.0
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            if self.state == "closed":
                return True
            if self.state == "open" and now() - self.opened_at >= self.reset_s:
                self.state = "half-open"
                return True
            return False

    def record(self, success: bool) -> None:
        with self.lock:
            if self.state == "open":
                return
            if success:
                self.failures = 0
                self.state = "closed"
            else:
                self.failures += 1
                if self.state == "half-open" or self.failures >= self.failure_threshold:
                    self.state = "open"
                    self.opened_at = now()

class TokenBucket:
    def __init__(self, rate_per_s: float, burst: int):
        self.rate_per_s = rate_per_s
        self.burst = burst
        self.tokens = float(burst)
        self.updated_at = now()
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            timestamp = now()
            self.tokens = min(self.burst, self.tokens + max(0.0, timestamp - self.updated_at) * self.rate_per_s)
            self.updated_at = timestamp
            if self.tokens < 1:
                return False
            self.tokens -= 1
            return True

def should_shed(inflight: int, recent_p95_ttft_ms: float | None) -> bool:
    # Avoid permanent rejection from a stale rolling latency window.
    limit = CONFIG["max_inflight"]
    if recent_p95_ttft_ms is not None and recent_p95_ttft_ms > 800:
        limit = min(limit, 6)
    return inflight >= limit

def now() -> float:
    return time.monotonic()