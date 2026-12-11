---
title: Settings and checks
sidebar_position: 9
---

<Since v="1.0.1" />
<Changed v="1.0.1" />
<Changed v="1.2.8" />

| Setting | Default | Meaning |
|---|---|---|
| `GLOBAL_CONFIG_CATEGORIES` | `()` | sequence of `CategoryDefinition` |
| `GLOBAL_CONFIG_DEFINITIONS` | `()` | sequence of `SettingDefinition` and `ProviderDefinition` entries |
| `GLOBAL_CONFIG_ENCRYPTION_KEY` | unset | secret string for `SECURE` values |
| `GLOBAL_CONFIG_CACHE_ALIAS` | `'default'` | Django cache alias |

Declare project keys and library registrations in the same list. Existing `GLOBAL_CONFIG_PROVIDERS` lists remain supported.
Without `GLOBAL_CONFIG_ENCRYPTION_KEY`, `SECURE`
values are stored as plain text.

## Optional Celery

```bash
pip install 'django-gc[celery]'
```

The task name is `django_gc.refresh_global_configs_cache`. Queue and beat schedule belong to the project.

```python
from django_gc.tasks import refresh_global_configs_cache
```

## Recommendations

<Changed v="1.2.7" />

Keep keys in a project `StrEnum` and pass its members to `get_value()`, `get_values()` and `set_typed_value()`.

<Changed v="1.1.6" />

Use a cache backend shared by all workers and web processes to serve a snapshot. With `LocMemCache` or `DummyCache`, reads go to the database and the Celery refresh task returns `0`.
