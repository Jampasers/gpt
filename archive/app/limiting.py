from __future__ import annotations

import threading
import time


class RateLimiter:
    def __init__(self, limit: int, window_seconds: int, max_entries: int = 10000):
        self.limit = limit
        self.window_seconds = window_seconds
        self.max_entries = min(max_entries, 10000)
        self._lock = threading.Lock()
        self._windows: dict[str, tuple[int, int]] = {}

    def check(self, key_id: str) -> None:
        now = int(time.time())
        window = now // self.window_seconds
        with self._lock:
            start, count = self._windows.get(key_id, (window, 0))
            if start != window:
                start, count = window, 0
            if key_id not in self._windows and len(self._windows) >= self.max_entries:
                self._windows = {key: value for key, value in self._windows.items() if value[0] >= window}
                if len(self._windows) >= self.max_entries:
                    raise RateLimitError
            if count >= self.limit:
                raise RateLimitError
            self._windows[key_id] = (start, count + 1)


class RateLimitError(Exception):
    pass
