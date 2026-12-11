import ast
import json
import logging
import uuid
from collections.abc import Sequence
from datetime import date, datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import Any

from django.db import transaction
from django.utils import timezone

from django_gc.conf import decrypt_value, get_cache_alias, get_required_setting_keys
from django_gc.dto import GlobalConfigCacheValueDTO
from django_gc.enums import SettingType
from django_gc.exceptions import (
    GlobalConfigLockNotOwnedError,
    GlobalConfigNotFoundError,
    GlobalConfigParseError,
    GlobalConfigRefreshLockTimeoutError,
    GlobalConfigSnapshotIncompleteError,
    GlobalConfigValueError,
)
from django_gc.models import GlobalConfig
from django_gc.registry import GlobalConfigRegistryService
from django_gc.services.cache import CacheBackend, CacheLock
from django_gc.singleton import Singleton
from django_gc.utils import is_bool

logger = logging.getLogger(__name__)


class GlobalConfigService(Singleton):
    """
    Read and write typed GlobalConfig values and coordinate publication of the cache snapshot.

    Runtime reads use a shared cache when configured. Process-local and dummy backends use database reads.
    """

    CACHE_KEY_TEMPLATE = 'global-config:{key}'
    SNAPSHOT_READY_CACHE_KEY = 'global-config:snapshot-ready'
    SNAPSHOT_GENERATION_CACHE_KEY = 'global-config:snapshot-generation'
    REFRESH_LOCK_CACHE_KEY = 'global-config:refresh-lock'
    CACHE_TTL_SECONDS = 300
    REFRESH_LOCK_TIMEOUT_SECONDS = 30
    REFRESH_LOCK_BLOCKING_TIMEOUT_SECONDS = 35

    def __init__(self) -> None:
        cache: CacheBackend | None = getattr(self, '_cache', None)
        self._cache = cache if cache is not None else CacheBackend(alias=get_cache_alias())

    def build_cache_key(self, key: str | StrEnum) -> str:
        """
        Build the per-setting cache key after resolving any declared alias to its canonical name.
        """
        return self.CACHE_KEY_TEMPLATE.format(key=GlobalConfigRegistryService().resolve_key(key=str(key)))

    def get_value(self, key: str | StrEnum, *, use_cache: bool = True) -> Any:
        """
        Return the typed value for a canonical key or a declared alias.

        A cache miss rebuilds the snapshot before retrying this key. Use use_cache=False to read the database.
        """
        return self.get_values(key, use_cache=use_cache)[str(key)]

    def get_values(
        self, *setting_keys: str | StrEnum, keys: Sequence[str | StrEnum] | None = None, use_cache: bool = True
    ) -> dict[str, Any]:
        """
        Read the supplied keys together and return typed values by the supplied names, including aliases.

        With shared caching, read only the requested entries, rebuild the full snapshot once if any entry
        misses, and retry the request. Without shared caching or with use_cache=False, fetch the rows in
        one query in the caller's transaction. Raise GlobalConfigNotFoundError for a missing setting.
        """
        if keys is not None and setting_keys:
            raise TypeError('Pass GlobalConfig keys positionally or via keys=.')
        names = setting_keys if keys is None else keys
        if not names:
            return {}

        canonical_keys = GlobalConfigRegistryService().resolve_keys(keys=[str(key) for key in names])
        if use_cache and self._cache.is_shared:
            entries = self._get_shared_values(keys=list(dict.fromkeys(canonical_keys.values())))
        else:
            configs = GlobalConfig.objects.only('key', 'value', 'value_type', 'nullable').filter(
                pk__in=canonical_keys.values()
            )
            entries = {
                config.key: GlobalConfigCacheValueDTO(
                    value=self._parse_value(config=config), value_type=SettingType(config.value_type)
                )
                for config in configs
            }
        missing = set(canonical_keys.values()).difference(entries)
        if missing:
            raise GlobalConfigNotFoundError(key=sorted(missing)[0])

        values = {
            key: self._resolve_cache_value(key=key, cached_value=entry)
            for key, entry in entries.items()
        }
        return {key: values[canonical] for key, canonical in canonical_keys.items()}

    def _get_shared_values(self, *, keys: list[str]) -> dict[str, GlobalConfigCacheValueDTO]:
        """
        Read the canonical keys from the shared cache and retry once after a full refresh on a miss.
        """
        cache_keys = {self.CACHE_KEY_TEMPLATE.format(key=key): key for key in keys}
        requested_cache_keys = list(cache_keys)
        entries = self._read_cache_values(cache_keys=requested_cache_keys)
        if len(entries) != len(requested_cache_keys):
            self.refresh_cache(requested_cache_keys=requested_cache_keys)
            entries = self._read_cache_values(cache_keys=requested_cache_keys)
        return {cache_keys[cache_key]: entry for cache_key, entry in entries.items()}

    def refresh_value(self, key: str | StrEnum) -> None:
        """
        Refresh the cache entry for a single setting under the shared refresh lock.

        Invalidate the old entry before reading the row and publish the parsed replacement after checking
        lock ownership. Skip the operation when settings are read directly from the database.
        """
        if not self._cache.is_shared:
            return
        key = GlobalConfigRegistryService().resolve_key(key=str(key))
        lock = self._cache.get_lock(key=self.REFRESH_LOCK_CACHE_KEY, timeout=self.REFRESH_LOCK_TIMEOUT_SECONDS)
        acquired = lock.acquire(blocking=True, blocking_timeout=self.REFRESH_LOCK_BLOCKING_TIMEOUT_SECONDS)
        if not acquired:
            raise GlobalConfigRefreshLockTimeoutError()

        cache_key = self.build_cache_key(key=key)
        try:
            self._cache.delete(key=cache_key)
            config = GlobalConfig.objects.only('key', 'value', 'value_type', 'nullable').filter(pk=str(key)).first()
            if config is None:
                raise GlobalConfigNotFoundError(key=str(key))
            self._cache.set_many_if_lock_owned(
                values={
                    cache_key: GlobalConfigCacheValueDTO(
                        value=self._parse_value(config=config), value_type=SettingType(config.value_type)
                    )
                },
                lock=lock,
                timeout=self.CACHE_TTL_SECONDS
            )
        finally:
            try:
                lock.release()
            except GlobalConfigLockNotOwnedError:
                logger.warning({'message': 'GlobalConfig refresh lock expired before release.', 'data': {}})

    def refresh_cache(
        self, requested_cache_key: str | None = None, *, requested_cache_keys: Sequence[str] = ()
    ) -> int:
        """
        Rebuild the full cache snapshot under the refresh lock and return the number of settings written.

        For a lookup, reuse a snapshot containing the requested entries if another worker publishes it
        while this call waits. Return zero on reuse or when there is no shared cache.
        """
        if not self._cache.is_shared:
            return 0
        requested = list(dict.fromkeys(requested_cache_keys))
        if requested_cache_key is not None and requested_cache_key not in requested:
            requested.append(requested_cache_key)
        previous_generation: object = self._cache.get(key=self.SNAPSHOT_GENERATION_CACHE_KEY) if requested else None
        lock = self._cache.get_lock(key=self.REFRESH_LOCK_CACHE_KEY, timeout=self.REFRESH_LOCK_TIMEOUT_SECONDS)
        acquired = lock.acquire(blocking=True, blocking_timeout=self.REFRESH_LOCK_BLOCKING_TIMEOUT_SECONDS)
        if not acquired:
            return self._handle_refresh_lock_timeout(
                requested_cache_keys=requested, previous_generation=previous_generation
            )

        try:
            if requested and self._is_requested_snapshot_available(
                requested_cache_keys=requested, previous_generation=previous_generation
            ):
                return 0
            return self._refresh_cache_locked(lock=lock)
        finally:
            try:
                lock.release()
            except GlobalConfigLockNotOwnedError:
                logger.warning({'message': 'GlobalConfig refresh lock expired before release.', 'data': {}})

    def _handle_refresh_lock_timeout(
        self, *, requested_cache_keys: list[str], previous_generation: object
    ) -> int:
        """
        Reuse a published snapshot after a lock timeout if it contains all requested cache entries.
        """
        logger.warning({'message': 'GlobalConfig refresh lock wait timed out.', 'data': {}})
        if requested_cache_keys:
            if self._is_requested_snapshot_available(
                requested_cache_keys=requested_cache_keys,
                previous_generation=previous_generation
            ):
                return 0
        elif self.is_cache_ready():
            return 0
        raise GlobalConfigRefreshLockTimeoutError()

    def _is_requested_snapshot_available(
        self, *, requested_cache_keys: list[str], previous_generation: object
    ) -> bool:
        """
        Reuse a new full publication containing the requested entries, excluding single-setting updates.
        """
        generation: object = self._cache.get(key=self.SNAPSHOT_GENERATION_CACHE_KEY)
        if not isinstance(generation, str) or generation == previous_generation:
            return False
        return len(self._read_cache_values(cache_keys=requested_cache_keys)) == len(requested_cache_keys)

    def _refresh_cache_locked(self, lock: CacheLock) -> int:
        """
        Read and parse every active setting before publishing the entries and readiness marker.

        Raise GlobalConfigSnapshotIncompleteError for missing declared rows and verify lock ownership before
        writing.
        """
        required_keys = get_required_setting_keys()
        configs: list[GlobalConfig] = list(
            GlobalConfig.objects.only('key', 'value', 'value_type', 'nullable').filter(pk__in=required_keys)
        )
        config_keys = {str(config.key) for config in configs}
        missing_keys = required_keys - config_keys
        if missing_keys:
            raise GlobalConfigSnapshotIncompleteError(missing_keys=missing_keys)

        values: dict[str, Any] = {
            self.CACHE_KEY_TEMPLATE.format(key=config.key): GlobalConfigCacheValueDTO(
                value=self._parse_value(config=config), value_type=SettingType(config.value_type)
            )
            for config in configs
        }
        values[self.SNAPSHOT_READY_CACHE_KEY] = True
        values[self.SNAPSHOT_GENERATION_CACHE_KEY] = uuid.uuid4().hex
        self._cache.set_many_if_lock_owned(values=values, lock=lock, timeout=self.CACHE_TTL_SECONDS)
        return len(configs)

    def is_cache_ready(self) -> bool:
        """
        Require the readiness marker and a typed cache entry for every active definition.

        Check the cache and the code-defined catalog without querying the settings tables.
        Return False when settings are read directly from the database.
        """
        if not self._cache.is_shared:
            return False
        marker = self._cache.get(key=self.SNAPSHOT_READY_CACHE_KEY, default=False)
        if marker is not True:
            return False

        cache_keys = [self.CACHE_KEY_TEMPLATE.format(key=key) for key in sorted(get_required_setting_keys())]
        return len(self._read_cache_values(cache_keys=cache_keys)) == len(cache_keys)

    def _read_cache_values(self, *, cache_keys: list[str]) -> dict[str, GlobalConfigCacheValueDTO]:
        """
        Read the requested entries and ignore legacy entries written without a TTL.
        """
        if len(cache_keys) == 1:
            cache_key = cache_keys[0]
            cached = {cache_key: self._cache.get(key=cache_key)}
        else:
            cached = self._cache.get_many(keys=cache_keys)
        return {
            key: value for key, value in cached.items()
            if isinstance(value, GlobalConfigCacheValueDTO) and getattr(value, 'has_expiry', False)
        }

    @classmethod
    def _resolve_cache_value(cls, key: str, cached_value: GlobalConfigCacheValueDTO) -> Any:
        """
        Return the runtime value from a typed cache entry.

        Resolve secure values in memory on read and raise GlobalConfigParseError if the stored value cannot
        be decrypted.
        """
        if cached_value.value_type != SettingType.SECURE:
            return cached_value.value
        if cached_value.value is None:
            return None

        decrypted_value = decrypt_value(text=str(cached_value.value))
        if decrypted_value is None:
            raise GlobalConfigParseError(key=key, value_type=cached_value.value_type)
        return decrypted_value

    @classmethod
    @transaction.atomic
    def set_value(cls, key: str | StrEnum, value: Any) -> GlobalConfig:
        """
        Write a storage-format value to an existing setting and return its model.

        Resolve aliases and lock the target row before saving. Raise GlobalConfigNotFoundError if the row
        has not been initialized.
        """
        key = GlobalConfigRegistryService().resolve_key(key=str(key))
        config: GlobalConfig | None = GlobalConfig.objects.select_for_update().filter(pk=str(key)).first()
        if config is None:
            raise GlobalConfigNotFoundError(key=str(key))

        config.value = value
        config.save(update_fields=['value', 'updated_at'])
        return config

    @classmethod
    def lock_values(cls, *, keys: list[str]) -> None:
        """
        Lock existing setting rows by canonical primary key in stable order.

        Call this inside the caller's transaction. Raise GlobalConfigNotFoundError if any requested setting
        is absent.
        """
        keys = list(GlobalConfigRegistryService().resolve_keys(keys=keys).values())
        locked_keys = set(
            GlobalConfig.objects.select_for_update().filter(pk__in=keys).order_by('pk').values_list('pk', flat=True)
        )
        missing = set(keys).difference(locked_keys)
        if missing:
            raise GlobalConfigNotFoundError(key=sorted(missing)[0])

    @classmethod
    @transaction.atomic
    def set_typed_value(cls, *, key: str | StrEnum, value: Any) -> GlobalConfig:
        """
        Validate and serialize a Python value before saving it to an existing setting.

        Resolve aliases, lock the row and apply the owning provider's rules inside the transaction. Return
        the updated model after checking that the serialized value can be parsed.
        """
        registry = GlobalConfigRegistryService()
        key = registry.resolve_key(key=str(key))
        config = GlobalConfig.objects.select_for_update().filter(pk=key).first()
        if config is None:
            raise GlobalConfigNotFoundError(key=key)
        normalized = registry.validate_change(key=key, value=value)
        value_type = SettingType(config.value_type)
        if value_type == SettingType.JSON:
            stored = json.dumps(normalized)
        elif value_type in {SettingType.STRING_ARRAY, SettingType.INTEGER_ARRAY,
                            SettingType.FLOAT_ARRAY, SettingType.DECIMAL_ARRAY}:
            stored = ';'.join(str(item) for item in normalized)
        elif normalized is None:
            stored = None
        else:
            stored = str(normalized)
        config.value = stored
        cls._parse_value(config=config)
        config.save(update_fields=['value', 'updated_at'])
        return config

    @classmethod
    def parse_value(cls, *, config: GlobalConfig) -> Any:
        """
        Parse a model's stored value according to its declared type without consulting the cache.

        Secure values retain their stored representation. Runtime reads perform decryption separately.
        """
        return cls._parse_value(config=config)

    @classmethod
    def _parse_value(cls, config: GlobalConfig) -> Any:
        """
        Convert the stored representation into the type declared on the setting row.

        Return None for an empty nullable setting. Raise GlobalConfigValueError for an empty required value
        and GlobalConfigParseError when conversion fails.
        """
        if config.value is None or config.value == '':
            if config.nullable:
                return None
            raise GlobalConfigValueError(key=config.key, value_type=config.value_type)

        try:
            value = config.value
            value_type = SettingType(config.value_type)
            match value_type:
                case SettingType.STRING:
                    return value
                case SettingType.SECURE:
                    return value
                case SettingType.BOOLEAN:
                    return is_bool(value)
                case SettingType.INTEGER:
                    return int(value)
                case SettingType.FLOAT:
                    return float(value)
                case SettingType.DECIMAL:
                    return Decimal(value)
                case SettingType.DATE:
                    return date.fromisoformat('-'.join(reversed(value.split('.'))))
                case SettingType.TIME:
                    return time.fromisoformat(value)
                case SettingType.DATETIME:
                    naive_value = datetime.strptime(value, '%d.%m.%Y %H:%M:%S')
                    return timezone.make_aware(naive_value)
                case SettingType.INTEGER_ARRAY:
                    return list(map(int, value.split(';'))) if value else list[int]()
                case SettingType.STRING_ARRAY:
                    return list(map(str, value.split(';'))) if value else list[str]()
                case SettingType.FLOAT_ARRAY:
                    return list(map(float, value.split(';'))) if value else list[float]()
                case SettingType.DECIMAL_ARRAY:
                    return list(map(Decimal, value.split(';'))) if value else list[Decimal]()
                case SettingType.STRING_CHOICES:
                    return str(value)
                case SettingType.INTEGER_CHOICES:
                    return int(value)
                case SettingType.FLOAT_CHOICES:
                    return float(value)
                case SettingType.DECIMAL_CHOICES:
                    return Decimal(value)
                case SettingType.JSON:
                    return cls._parse_json_like(value=value)
                case SettingType.INTEGER_MULTIPLE_CHOICES | SettingType.FLOAT_MULTIPLE_CHOICES:
                    return json.loads(value)
                case SettingType.STRING_MULTIPLE_CHOICES:
                    return cls._parse_json_like(value=value)
                case SettingType.UUID:
                    return uuid.UUID(value)
                case _:
                    raise GlobalConfigValueError(key=config.key, value_type=value_type)
        except GlobalConfigValueError:
            raise
        except (TypeError, ValueError, SyntaxError, json.JSONDecodeError) as e:
            raise GlobalConfigParseError(key=config.key, value_type=config.value_type) from e

    @classmethod
    def _parse_json_like(cls, value: str) -> Any:
        """
        Parse JSON, falling back to Python literal syntax for previously stored values.

        Let an invalid literal raise so the caller can report the setting and its type.
        """
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return ast.literal_eval(value)
