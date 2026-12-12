---
title: Cache
sidebar_position: 8
---

<Since v="1.0.1" />
<Changed v="1.0.3" />
<Changed v="1.1.6" />
<Changed v="1.2.7" />

Django-GC reads directly from the database with `LocMemCache` or `DummyCache`. Batch reads fetch the requested settings in one query. In this mode `refresh_cache()` and the Celery task return `0`, and `is_cache_ready()` returns `False`. A configured shared backend must be available to read its snapshot.

The snapshot lives in Django's cache, alias `GLOBAL_CONFIG_CACHE_ALIAS` (default `default`).

| Key | Meaning | TTL |
|---|---|---|
| `global-config:{key}` | one typed DTO | 300 seconds |
| `global-config:snapshot-ready` | full snapshot marker | 300 seconds |
| `global-config:snapshot-generation` | identity of the last full publication | 300 seconds |
| `global-config:refresh-lock` | refresh lock | 30 seconds |

The service waits up to 35 seconds for the refresh lock. A lookup can reuse a full snapshot published during the wait if it contains all requested entries. Otherwise, a timed-out lookup raises `GlobalConfigRefreshLockTimeoutError`. Publication requires ownership of the lock.

`get_value(key)` reads one cache entry and `get_values(*keys)` reads only the requested entries in one batch.
A miss or an eviction rebuilds every declared setting under the same refresh lock and then retries the
requested entries. Waiting readers can reuse a newly published full snapshot. A single-key update leaves
the generation unchanged, so it cannot substitute for a full refresh. Entries written without a TTL are
treated as misses. Secure entries retain their encrypted representation when encryption is configured.

The service parses every declared setting before publishing the entries, readiness marker and generation
in one `cache.set_many` call. For atomic publication, use a shared backend that writes these batches in one
transaction, such as Django's Redis cache or django-valkey with its default client.

After one `GlobalConfig` row is saved and its transaction commits, Django-GC acquires the shared refresh lock, reads that row, and replaces only its typed cache entry. Other entries are not read or changed. Full snapshot publication remains the recovery and reconciliation mechanism for cache misses, initialization, and the optional periodic task.

`is_cache_ready()` checks the marker and every declared key as a DTO, without reading the database.

See the [operations guide](./operations.md#share-and-verify-the-snapshot) for startup and recovery checks.
