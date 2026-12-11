---
title: Настройки и проверки
sidebar_position: 9
---

<Since v="1.0.1" />
<Changed v="1.0.1" />
<Changed v="1.2.8" />

| Настройка | По умолчанию | Смысл |
|---|---|---|
| `GLOBAL_CONFIG_CATEGORIES` | `()` | последовательность `CategoryDefinition` |
| `GLOBAL_CONFIG_DEFINITIONS` | `()` | последовательность `SettingDefinition` и `ProviderDefinition` |
| `GLOBAL_CONFIG_ENCRYPTION_KEY` | не задано | секретная строка для значений `SECURE` |
| `GLOBAL_CONFIG_CACHE_ALIAS` | `'default'` | алиас Django cache |

Ключи проекта и регистрации библиотек объявляются в одном списке. Прежние списки `GLOBAL_CONFIG_PROVIDERS` поддерживаются.
Без `GLOBAL_CONFIG_ENCRYPTION_KEY` значения `SECURE`
хранятся открытым текстом.

## Необязательный Celery

```bash
pip install 'django-gc[celery]'
```

Имя задачи — `django_gc.refresh_global_configs_cache`. Очередь и beat-расписание задаёт проект.

```python
from django_gc.tasks import refresh_global_configs_cache
```

## Рекомендации

<Changed v="1.2.7" />

Храните ключи в проектном `StrEnum` и передавайте его элементы в `get_value()`, `get_values()` и `set_typed_value()`.

<Changed v="1.1.6" />

Чтобы использовать снимок, настройте общий кэш для веб-процессов и воркеров. При `LocMemCache` или `DummyCache` библиотека читает настройки из базы, а задача обновления возвращает `0`.
