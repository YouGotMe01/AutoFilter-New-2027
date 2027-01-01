from collections import OrderedDict
import time


class TTLCache:
    """Lightweight bounded LRU + TTL cache using stdlib only."""

    __slots__ = ("maxsize", "ttl", "_data")

    def __init__(self, maxsize: int = 1024, ttl: float = 3600):
        self.maxsize = maxsize
        self.ttl = ttl
        self._data = OrderedDict()

    def _evict_expired(self, now: float):
        while self._data:
            key, (expires_at, _) = next(iter(self._data.items()))
            if expires_at <= now:
                self._data.popitem(last=False)
            else:
                break

    def get(self, key, default=None):
        entry = self._data.get(key)
        if entry is None:
            return default
        expires_at, value = entry
        if expires_at <= time.monotonic():
            self._data.pop(key, None)
            return default
        self._data.move_to_end(key)
        return value

    def __getitem__(self, key):
        value = self.get(key, _MISSING)
        if value is _MISSING:
            raise KeyError(key)
        return value

    def __setitem__(self, key, value):
        now = time.monotonic()
        expires_at = now + self.ttl
        if key in self._data:
            self._data.pop(key, None)
        elif len(self._data) >= self.maxsize:
            self._evict_expired(now)
            while len(self._data) >= self.maxsize:
                self._data.popitem(last=False)
        self._data[key] = (expires_at, value)

    def __contains__(self, key):
        return self.get(key, _MISSING) is not _MISSING

    def pop(self, key, default=None):
        entry = self._data.pop(key, None)
        if entry is None:
            return default
        expires_at, value = entry
        if expires_at <= time.monotonic():
            return default
        return value

    def clear(self):
        self._data.clear()

    def keys(self):
        now = time.monotonic()
        return [k for k, (exp, _) in list(self._data.items()) if exp > now]

    def __len__(self):
        now = time.monotonic()
        return sum(1 for exp, _ in self._data.values() if exp > now)


_MISSING = object()
