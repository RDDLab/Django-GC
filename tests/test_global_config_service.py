from dataclasses import replace
from unittest.mock import patch

from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings

from django_gc.conf import get_setting_definitions
from django_gc.dto import GlobalConfigCacheValueDTO
from django_gc.enums import SettingType
from django_gc.exceptions import (
    GlobalConfigLockNotOwnedError,
    GlobalConfigNotFoundError,
    GlobalConfigParseError,
    GlobalConfigRefreshLockTimeoutError,
    GlobalConfigSnapshotIncompleteError,
)
from django_gc.models import GlobalConfig
from django_gc.registry import resolve_key
from django_gc.services import GlobalConfigService
from tests.crypto import encrypt_text
from tests.definitions import TEST_DEFINITIONS
from tests.fakes import FakeCacheBackend, FakeLock

PAGINATION_KEY = 'platform.pagination_size'
SECRET_KEY = 'auth.secret_token'
OPTIONAL_KEY = 'platform.optional_note'


class GlobalConfigServiceTestCase(TestCase):
    """
    Exercise typed reads and snapshot publication against a controlled cache and refresh lease.

    Cover cache misses, failed refreshes and another worker publishing while a reader waits.
    """

    def setUp(self) -> None:
        cache.clear()
        self.service = GlobalConfigService()
        self._original_cache = self.service._cache

    def tearDown(self) -> None:
        self.service._cache = self._original_cache
        cache.clear()

    def create_service(
        self, *, backend: FakeCacheBackend | None = None
    ) -> tuple[GlobalConfigService, FakeCacheBackend]:
        """
        Supply a GlobalConfigService instance wired to the deterministic fake cache for one test.
        """
        backend = backend or FakeCacheBackend()
        self.service._cache = backend
        return self.service, backend

    def complete_snapshot(self) -> dict[str, object]:
        """
        Build the complete typed entry set and readiness marker used to simulate a successful publication.
        """
        values: dict[str, object] = {
            GlobalConfigService.SNAPSHOT_READY_CACHE_KEY: True,
            GlobalConfigService.SNAPSHOT_GENERATION_CACHE_KEY: 'published-generation'
        }
        values.update(
            {
                self.service.build_cache_key(key=item.key): GlobalConfigCacheValueDTO(
                    value=None, value_type=SettingType.STRING
                )
                for item in TEST_DEFINITIONS
            }
        )
        return values

    def test_cache_hit_does_not_read_database(self) -> None:
        """
        Verify that a typed cache hit returns immediately without a database query or refresh lease.
        """
        key = self.service.build_cache_key(key=PAGINATION_KEY)
        backend = FakeCacheBackend({key: GlobalConfigCacheValueDTO(value=42, value_type=SettingType.INTEGER)})
        service, _ = self.create_service(backend=backend)

        value = service.get_value(key=PAGINATION_KEY)

        self.assertEqual(value, 42)
        self.assertEqual(backend.get_calls, [key])
        self.assertEqual(backend.get_many_calls, [])
        self.assertEqual(backend.lock.acquire_count, 0)

    def test_warm_batch_reads_only_unique_requested_entries(self) -> None:
        """
        Read aliases, canonical names, ciphertext and nullable values in one cache operation.
        """
        alias = 'platform.page_size'
        definitions = [
            replace(item, previous_keys=[alias]) if item.key == PAGINATION_KEY else item
            for item in TEST_DEFINITIONS
        ]
        encrypted = encrypt_text('plain-secret')
        with override_settings(GLOBAL_CONFIG_DEFINITIONS=definitions), patch(
            'django_gc.conf.get_setting_definitions', wraps=get_setting_definitions
        ) as read_definitions:
            snapshot = self.complete_snapshot()
            pagination = self.service.build_cache_key(key=PAGINATION_KEY)
            optional = self.service.build_cache_key(key=OPTIONAL_KEY)
            secret = self.service.build_cache_key(key=SECRET_KEY)
            snapshot[pagination] = GlobalConfigCacheValueDTO(value=42, value_type=SettingType.INTEGER)
            snapshot[secret] = GlobalConfigCacheValueDTO(value=encrypted, value_type=SettingType.SECURE)
            service, backend = self.create_service(backend=FakeCacheBackend(snapshot))

            with self.assertNumQueries(0):
                result = service.get_values(alias, OPTIONAL_KEY, PAGINATION_KEY, SECRET_KEY)

        self.assertEqual(result, {alias: 42, OPTIONAL_KEY: None, PAGINATION_KEY: 42, SECRET_KEY: 'plain-secret'})
        self.assertEqual(list(result), [alias, OPTIONAL_KEY, PAGINATION_KEY, SECRET_KEY])
        self.assertEqual(backend.get_calls, [])
        self.assertEqual(backend.get_many_calls, [[pagination, optional, secret]])
        self.assertEqual(backend.lock.acquire_count, 0)
        self.assertEqual(backend.values[secret].value, encrypted)
        read_definitions.assert_called_once_with()

    def test_alias_index_tracks_django_settings_overrides(self) -> None:
        """
        Rebuild the alias index on entry to and exit from an override of the declared catalog.
        """
        alias = 'platform.page_size'
        self.assertEqual(resolve_key(key=alias), alias)
        definitions = [
            replace(item, previous_keys=[alias]) if item.key == PAGINATION_KEY else item
            for item in TEST_DEFINITIONS
        ]

        with override_settings(GLOBAL_CONFIG_DEFINITIONS=definitions):
            self.assertEqual(resolve_key(key=alias), PAGINATION_KEY)

        self.assertEqual(resolve_key(key=alias), alias)

    def test_empty_batch_never_reads_cache_or_database(self) -> None:
        """
        Return an empty mapping without inspecting configuration storage.
        """
        service, backend = self.create_service()

        with self.assertNumQueries(0):
            self.assertEqual(service.get_values(), {})
            self.assertEqual(service.get_values(keys=[], use_cache=False), {})

        self.assertEqual(backend.get_calls, [])
        self.assertEqual(backend.get_many_calls, [])
        self.assertEqual(backend.lock.acquire_count, 0)

    def test_batch_miss_publishes_all_entries_and_rereads_only_requested_batch(self) -> None:
        """
        After a partial hit, return the requested values from one rebuilt snapshot with five-minute entries.
        """
        pagination = self.service.build_cache_key(key=PAGINATION_KEY)
        secret = self.service.build_cache_key(key=SECRET_KEY)
        service, backend = self.create_service(backend=FakeCacheBackend({
            pagination: GlobalConfigCacheValueDTO(value=999, value_type=SettingType.INTEGER)
        }))
        GlobalConfig.objects.filter(pk=PAGINATION_KEY).update(value='42')

        with self.assertNumQueries(1):
            values = service.get_values(keys=[PAGINATION_KEY, SECRET_KEY])

        self.assertEqual(values, {PAGINATION_KEY: 42, SECRET_KEY: 'secret'})
        self.assertEqual(backend.get_many_calls, [[pagination, secret], [pagination, secret]])
        self.assertEqual(backend.lock.acquire_count, 1)
        self.assertEqual(backend.lock.release_count, 1)
        self.assertEqual(backend.write_timeouts, [300])
        self.assertEqual(set(backend.mset_calls[0]), set(self.complete_snapshot()))

    def test_batch_waiter_reuses_publication_without_checking_unrequested_entries(self) -> None:
        """
        Simulate another worker publishing the snapshot while the requesting worker acquires the lease.
        """
        pagination = self.service.build_cache_key(key=PAGINATION_KEY)
        optional = self.service.build_cache_key(key=OPTIONAL_KEY)
        snapshot = self.complete_snapshot()
        snapshot[pagination] = GlobalConfigCacheValueDTO(value=42, value_type=SettingType.INTEGER)
        service, backend = self.create_service()

        backend.lock.on_acquire = lambda: backend.values.update(snapshot)
        with self.assertNumQueries(0):
            self.assertEqual(service.get_values(PAGINATION_KEY, OPTIONAL_KEY), {PAGINATION_KEY: 42, OPTIONAL_KEY: None})

        self.assertEqual(backend.get_many_calls, [[pagination, optional]] * 3)
        self.assertEqual(backend.mset_calls, [])
        self.assertEqual(backend.lock.release_count, 1)

    def test_single_setting_refill_cannot_replace_the_required_full_refresh(self) -> None:
        """
        Rebuild the catalog when a per-key update fills the miss while the reader waits for the lease.
        """
        key = self.service.build_cache_key(key=PAGINATION_KEY)
        previous = self.complete_snapshot()
        previous.pop(key)
        service, backend = self.create_service(backend=FakeCacheBackend(previous))
        backend.lock.on_acquire = lambda: backend.values.update({
            key: GlobalConfigCacheValueDTO(value=999, value_type=SettingType.INTEGER)
        })
        GlobalConfig.objects.filter(pk=PAGINATION_KEY).update(value='42')

        with self.assertNumQueries(1):
            self.assertEqual(service.get_value(PAGINATION_KEY), 42)

        self.assertEqual(set(backend.mset_calls[0]), set(self.complete_snapshot()))
        self.assertNotEqual(
            backend.values[service.SNAPSHOT_GENERATION_CACHE_KEY], previous[service.SNAPSHOT_GENERATION_CACHE_KEY]
        )

    def test_previous_typed_entry_without_expiry_forces_refresh(self) -> None:
        """
        Replace an entry serialized before TTL support even when its previous value was typed.
        """
        key = self.service.build_cache_key(key=PAGINATION_KEY)
        old_entry = GlobalConfigCacheValueDTO(value=999, value_type=SettingType.INTEGER)
        object.__delattr__(old_entry, 'has_expiry')
        service, backend = self.create_service(backend=FakeCacheBackend({key: old_entry}))
        GlobalConfig.objects.filter(pk=PAGINATION_KEY).update(value='42')

        self.assertEqual(service.get_value(PAGINATION_KEY), 42)
        self.assertEqual(backend.write_timeouts, [300])

    def test_refresh_value_replaces_only_changed_cache_entry(self) -> None:
        """
        Verify that refreshing one setting replaces its entry while leaving the other settings untouched.
        """
        GlobalConfig.objects.filter(pk=PAGINATION_KEY).update(value='42')
        changed_key = self.service.build_cache_key(key=PAGINATION_KEY)
        other_key = self.service.build_cache_key(key='platform.maintenance_enabled')
        service, backend = self.create_service(
            backend=FakeCacheBackend(
                {
                    changed_key: GlobalConfigCacheValueDTO(value=25, value_type=SettingType.INTEGER),
                    other_key: GlobalConfigCacheValueDTO(value=True, value_type=SettingType.BOOLEAN),
                }
            )
        )

        service.refresh_value(key=PAGINATION_KEY)

        self.assertEqual(backend.values[changed_key].value, 42)
        self.assertIs(backend.values[other_key].value, True)
        self.assertEqual(backend.lock.acquire_count, 1)
        self.assertEqual(backend.lock.release_count, 1)
        self.assertEqual(len(backend.mset_calls), 1)
        self.assertEqual(set(backend.mset_calls[0]), {changed_key})
        self.assertEqual(backend.write_timeouts, [300])

    def test_cache_miss_refreshes_all_values_and_retries(self) -> None:
        """
        Verify that a lookup rebuilds the full snapshot on a miss, then returns the requested typed entry.
        """
        GlobalConfig.objects.filter(pk=PAGINATION_KEY).update(value='42')
        service, backend = self.create_service()

        value = service.get_value(key=PAGINATION_KEY)

        self.assertEqual(value, 42)
        self.assertEqual(backend.lock.acquire_count, 1)
        self.assertEqual(backend.lock.release_count, 1)

    def test_missing_value_after_refresh_raises_custom_error(self) -> None:
        """
        Expect GlobalConfigNotFoundError when a requested key is still missing after the refresh attempt.
        """
        service, _ = self.create_service()

        with self.assertRaises(GlobalConfigNotFoundError):
            service.get_value(key='missing-config-key')

    def test_refresh_publishes_every_typed_key(self) -> None:
        """
        Verify that the refresh writes all typed entries and the readiness marker in the same cache batch.
        """
        GlobalConfig.objects.filter(pk=PAGINATION_KEY).update(value='25')
        GlobalConfig.objects.filter(pk='platform.maintenance_enabled').update(value='True')
        service, backend = self.create_service()

        refreshed_count = service.refresh_cache()

        self.assertEqual(refreshed_count, GlobalConfig.objects.count())
        self.assertEqual(backend.values['global-config:platform.pagination_size'].value, 25)
        self.assertIs(backend.values['global-config:snapshot-ready'], True)
        self.assertIsInstance(backend.values['global-config:snapshot-generation'], str)

    def test_secure_value_stays_encrypted_in_cache(self) -> None:
        """
        Verify that an encrypted secure value remains ciphertext in the published snapshot.
        """
        GlobalConfig.objects.filter(pk=SECRET_KEY).update(value='encrypted-secret')
        service, backend = self.create_service()

        service.refresh_cache()

        cached_value = backend.values['global-config:auth.secret_token']
        self.assertEqual(cached_value.value, 'encrypted-secret')
        self.assertEqual(cached_value.value_type, SettingType.SECURE)

    def test_secure_value_is_decrypted_only_on_read(self) -> None:
        """
        Verify that a typed read returns plaintext while its cached entry retains the original token.
        """
        cache_key = self.service.build_cache_key(key=SECRET_KEY)
        encrypted_value = encrypt_text('plain-secret')
        service, _ = self.create_service(
            backend=FakeCacheBackend(
                {cache_key: GlobalConfigCacheValueDTO(value=encrypted_value, value_type=SettingType.SECURE)}
            )
        )

        value = service.get_value(key=SECRET_KEY)

        self.assertEqual(value, 'plain-secret')

    def test_legacy_plain_cache_value_forces_full_refresh(self) -> None:
        """
        Put an untyped value in the cache and verify that reading it triggers a full refresh.
        """
        key = self.service.build_cache_key(key=PAGINATION_KEY)
        GlobalConfig.objects.filter(pk=PAGINATION_KEY).update(value='42')
        service, backend = self.create_service(backend=FakeCacheBackend({key: 'legacy-plain-value'}))

        value = service.get_value(key=PAGINATION_KEY)

        self.assertEqual(value, 42)
        self.assertEqual(backend.lock.acquire_count, 1)

    def test_nullable_none_is_a_valid_cached_result(self) -> None:
        """
        Verify that a typed entry containing None represents a valid cache hit for a nullable setting.
        """
        GlobalConfig.objects.filter(pk='platform.optional_note').update(value=None, nullable=True)
        service, _ = self.create_service()

        self.assertIsNone(service.get_value(key='platform.optional_note'))

    def test_invalid_value_stops_full_refresh(self) -> None:
        """
        Verify that a stored value that fails parsing prevents a partial snapshot from being published.
        """
        GlobalConfig.objects.filter(pk=PAGINATION_KEY).update(value='not-an-integer')
        service, backend = self.create_service()

        with self.assertRaises(GlobalConfigParseError):
            service.refresh_cache()

        self.assertEqual(backend.mset_calls, [])

    def test_waiting_reader_skips_database_refresh_after_snapshot_publish(self) -> None:
        """
        Simulate another worker publishing while a reader waits and verify that the reader reuses the
        snapshot.
        """
        key = self.service.build_cache_key(key=PAGINATION_KEY)
        lock = FakeLock()
        snapshot = self.complete_snapshot()
        snapshot[key] = GlobalConfigCacheValueDTO(value=25, value_type=SettingType.INTEGER)
        backend = FakeCacheBackend(lock=lock)
        lock.on_acquire = lambda: backend.values.update(snapshot)
        service, _ = self.create_service(backend=backend)

        refreshed_count = service.refresh_cache(requested_cache_key=key)

        self.assertEqual(refreshed_count, 0)
        self.assertEqual(backend.mset_calls, [])
        self.assertEqual(lock.release_count, 1)

    def test_expired_owner_does_not_publish_snapshot(self) -> None:
        """
        Simulate an expired lease and verify that the previous owner cannot publish the snapshot.
        """
        lock = FakeLock(lose_ownership_before_publish=True)
        backend = FakeCacheBackend(lock=lock)
        service, _ = self.create_service(backend=backend)

        with self.assertRaises(GlobalConfigLockNotOwnedError):
            service.refresh_cache()

        self.assertEqual(backend.mset_calls, [])
        self.assertEqual(lock.release_count, 0)

    def test_lock_timeout_does_not_publish_without_lock(self) -> None:
        """
        Expect a refresh timeout error when the wait expires without a usable snapshot or a lease.
        """
        lock = FakeLock(is_acquired=False)
        backend = FakeCacheBackend(lock=lock)
        service, _ = self.create_service(backend=backend)

        with self.assertRaises(GlobalConfigRefreshLockTimeoutError):
            service.refresh_cache()

        self.assertEqual(backend.mset_calls, [])
        self.assertEqual(lock.release_count, 0)

    def test_lock_timeout_accepts_snapshot_published_by_owner(self) -> None:
        """
        Verify that a timed-out caller can use the complete snapshot written by the lease owner.
        """
        key = self.service.build_cache_key(key=PAGINATION_KEY)
        lock = FakeLock(is_acquired=False)
        snapshot = self.complete_snapshot()
        snapshot[key] = GlobalConfigCacheValueDTO(value=25, value_type=SettingType.INTEGER)
        backend = FakeCacheBackend(lock=lock)
        lock.on_acquire = lambda: backend.values.update(snapshot)
        service, _ = self.create_service(backend=backend)

        refreshed_count = service.refresh_cache(requested_cache_key=key)

        self.assertEqual(refreshed_count, 0)
        self.assertEqual(backend.mset_calls, [])

    def test_readiness_requires_marker_and_every_config_key(self) -> None:
        """
        Verify that a readiness marker is insufficient when an active setting is missing from the cache.
        """
        backend = FakeCacheBackend(self.complete_snapshot())
        service, _ = self.create_service(backend=backend)

        self.assertTrue(service.is_cache_ready())
        expected_keys = [
            self.service.build_cache_key(key=item.key)
            for item in sorted(TEST_DEFINITIONS, key=lambda item: str(item.key))
        ]
        self.assertEqual(backend.get_many_calls, [expected_keys])

    def test_readiness_fails_without_snapshot_marker(self) -> None:
        """
        Verify that the typed cache entries alone are insufficient to report a complete snapshot.
        """
        service, backend = self.create_service()

        self.assertFalse(service.is_cache_ready())
        self.assertEqual(backend.get_many_calls, [])

    def test_missing_database_key_stops_snapshot_publication(self) -> None:
        """
        Verify that a missing declared row raises the incomplete-snapshot error before any entries are
        published.
        """
        table_name = GlobalConfig._meta.db_table
        with connection.cursor() as cursor:
            cursor.execute(f'DELETE FROM "{table_name}" WHERE "key" = %s', [PAGINATION_KEY])
        service, backend = self.create_service()

        with self.assertRaises(GlobalConfigSnapshotIncompleteError):
            service.refresh_cache()

        self.assertEqual(backend.mset_calls, [])
