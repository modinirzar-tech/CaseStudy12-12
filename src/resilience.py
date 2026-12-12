"""Circuit breaker: N consecutive failures open it for a cool-down; the router then skips that model."""
import threading, time


class CircuitBreaker:
    def __init__(self, threshold=3, cooldown_s=60.0):
        self.threshold, self.cooldown_s = threshold, cooldown_s
        self.fails, self.opened_at, self.lock = 0, None, threading.Lock()

    @property
    def state(self):
        with self.lock:
            if self.opened_at is None:
                return "closed"
            return "half-open" if time.time() - self.opened_at >= self.cooldown_s else "open"

    def allow(self):
        return self.state != "open"

    def record(self, ok: bool):
        with self.lock:
            if ok:
                self.fails, self.opened_at = 0, None
            else:
                self.fails += 1
                if self.fails >= self.threshold:
                    self.opened_at = time.time()

    def reset(self):
        with self.lock:
            self.fails, self.opened_at = 0, None


BREAKERS = {t: CircuitBreaker() for t in ("cheap", "strong", "xprov")}
