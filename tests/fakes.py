from collections.abc import Callable
from typing import Any

from django_gc.exceptions import GlobalConfigLockNotOwnedError
from django_gc.services.cache import CacheLock


class FakeLock:
    """
    Simulate acquiring, expiring and releasing the cache refresh lease without waiting on a backend.
    """

    def __init__(
        self, is_acquired: bool = True, lose_ownership_before_publish: bool = False,
        on_acquire: Callable[[], None] | None = None
    ) -> None:
        self.is_acquired = is_acquired
        self.on_acquire = on_acquire
        self.lose_ownership_before_publish = lose_ownership_before_publish
        self.is_owned = False
        self.acquire_count = 0
        self.release_count = 0
        self.token = 'fake-token'
        self.key = 'global-config:refresh-lock'
        self.timeout = 30

    def acquire(self, **_kwargs: object) -> bool:
        """
        Record the acquisition attempt and return the configured outcome.
        """
        self.acquire_count += 1
        if self.on_acquire is not None:
            self.on_acquire()
        self.is_owned = self.is_acquired
        return self.is_acquired

    def still_owned(self) -> bool:
        """
        Return the simulated ownership state so tests can force lease expiry.
        """
        return self.is_owned

    def release(self) -> None:
        """
        Release the fake lease, tracking the call and rejecting release after ownership is lost.
        """
        if not self.is_owned:
            raise GlobalConfigLockNotOwnedError()
        self.is_owned = False
        self.release_count += 1


class FakeCacheBackend:
    """
    Keep snapshot entries in memory and expose cache operations for deterministic assertions.
    """

    is_shared = True

    def __init__(self, values: dict[str, Any] | None = None, lock: FakeLock | None = None) -> None:
        self.values: dict[str, Any] = dict(values or {})
        self.lock = lock or FakeLock()
        self.get_calls: list[str] = []
        self.get_many_calls: list[list[str]] = []
        self.mset_calls: list[dict[str, Any]] = []
        self.write_timeouts: list[int] = []

    def get(self, key: str, default: Any = None) -> Any:
        """
        Return a prepared entry or the default supplied by the caller.
        """
        self.get_calls.append(key)
        return self.values.get(key, default)

    def get_many(self, keys: list[str]) -> dict[str, Any]:
        """
        Return only the requested entries present in the fake cache.
        """
        self.get_many_calls.append(keys)
        return {key: self.values[key] for key in keys if key in self.values}

    def set_many(self, values: dict[str, Any], *, timeout: int) -> None:
        """
        Record a snapshot write and merge the supplied entries into the in-memory cache.
        """
        self.mset_calls.append(values)
        self.write_timeouts.append(timeout)
        self.values.update(values)

    def delete(self, key: str) -> None:
        """
        Remove a cached entry if it exists.
        """
        self.values.pop(key, None)

    def get_lock(self, **_kwargs: object) -> FakeLock:
        """
        Return the configured lock so tests can control acquisition and ownership.
        """
        return self.lock

    def set_many_if_lock_owned(self, values: dict[str, Any], lock: FakeLock | CacheLock, *, timeout: int) -> None:
        """
        Publish the entries only if the fake lease remains owned at the time of publication.
        """
        fake_lock = lock
        if isinstance(fake_lock, FakeLock) and fake_lock.lose_ownership_before_publish:
            fake_lock.is_owned = False
        if not fake_lock.still_owned():
            raise GlobalConfigLockNotOwnedError()
        self.set_many(values=values, timeout=timeout)
