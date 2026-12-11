---
title: How it works
sidebar_position: 3
---

<Since v="1.0.1" />
<Changed v="1.1.4" />

Runtime code uses `get_value(key)` and `get_values(*keys)` through the same configuration service.
The following flow applies with a shared cache.

<Changed v="1.1.6" />
<Changed v="1.2.7" />

```mermaid
flowchart TD
    A["Read the requested cache entries"] --> B{"All entries present?"}
    B -->|Yes| C["Return typed values"]
    B -->|Miss| D["Read generation and wait for refresh lock"]
    D --> E{"New full snapshot with requested entries?"}
    E -->|Yes| H["Read the requested entries again"]
    E -->|No| F["Read and parse all declared settings"]
    F --> G["Publish entries and markers for 300 seconds"]
    G --> H
    H --> C
```

## Read contract

1. Resolve aliases and query only the requested keys in the shared cache. Treat missing entries and entries from earlier versions that lack a TTL as cache misses.
2. On a miss, read the current snapshot generation and wait for the refresh lock.
3. Reuse a full snapshot published during the wait if its generation changed and it contains the requested entries.
4. Otherwise, load every declared setting and parse its stored value. A missing row or invalid value aborts publication.
5. Publish the settings, readiness marker and new generation in one batch while the process owns the lock.
6. Read only the requested entries again and return their typed values. The stored form of a `SECURE` value is decoded in memory.

With `LocMemCache`, `DummyCache` or `use_cache=False`, the service reads the requested rows from the database in one query.
A committed save refreshes just its own entry. See [Cache](./cache.md) for lifetimes and locking.

## Refresh triggers

- synchronous cache miss
- targeted refresh of the saved key after `post_save` via `transaction.on_commit()`
- `initialize_global_configs` after commit
- optional Celery task `django_gc.refresh_global_configs_cache`

Initialization suppresses per-row refresh and schedules one full commit-time refresh.

Rows live in the explicit `global_configs` and `global_config_categories`
tables. The category table stores only numeric identifiers, while its Admin
labels come from project definitions.
