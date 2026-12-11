---
title: Начало работы
sidebar_position: 2
---

<Since v="1.0.1" />

Короткий путь от пустого Django-проекта до рабочего снимка Django-GC.

## Установка

```bash
pip install 'django-gc>=1.2.7'
```

```python
INSTALLED_APPS = [
    'django_gc',
    'django.contrib.admin',
    # ...
]
```

<Changed v="1.1.6" />

Настройте общий кэш, например Redis или Valkey, чтобы читать настройки из снимка. При `LocMemCache` по умолчанию или `DummyCache` библиотека читает настройки напрямую из базы.

## Django settings

Категории, ключи и ключ шифрования описываются в `settings` Django-проекта —
обычно в `settings.py` проекта или приложения. После `INSTALLED_APPS`
заполните три настройки:

1. `GLOBAL_CONFIG_CATEGORIES` — каталог категорий
2. `GLOBAL_CONFIG_DEFINITIONS` — типизированные ключи
3. `GLOBAL_CONFIG_ENCRYPTION_KEY` — секрет для значений `SECURE`

```python
from enum import StrEnum

from django_gc import CategoryDefinition, SettingDefinition, SettingType


class SettingKey(StrEnum):
    MAINTENANCE_ENABLED = 'platform.maintenance_enabled'
    PAGINATION_SIZE = 'platform.pagination_size'


GLOBAL_CONFIG_CATEGORIES = [
    CategoryDefinition(id=1, code='platform', name='Platform'),
]
GLOBAL_CONFIG_DEFINITIONS = [
    SettingDefinition(
        key=SettingKey.MAINTENANCE_ENABLED,
        description='Maintenance mode',
        default_value=False,
        value_type=SettingType.BOOLEAN,
        category_id=1
    ),
    SettingDefinition(
        key=SettingKey.PAGINATION_SIZE,
        description='Default page size',
        default_value=25,
        value_type=SettingType.INTEGER,
        category_id=1
    )
]
GLOBAL_CONFIG_ENCRYPTION_KEY = 'replace-with-a-long-random-secret'
```

Без `GLOBAL_CONFIG_ENCRYPTION_KEY` значения `SECURE` хранятся открытым текстом.

Затем migrate:

```bash
python manage.py migrate
python manage.py initialize_global_configs
```

<Changed v="1.1.5" />

Миграции создают только схему. Явно выполните `python manage.py initialize_global_configs` для создания категорий и ключей; рабочие значения сохраняются.

## Чтение и запись

<Since v="1.2.7" />

```python
from django_gc import get_value, get_values, set_typed_value

enabled = get_value(SettingKey.MAINTENANCE_ENABLED)
values = get_values(SettingKey.MAINTENANCE_ENABLED, SettingKey.PAGINATION_SIZE)
set_typed_value(key=SettingKey.MAINTENANCE_ENABLED, value=True)
```

Храните ключи в проектном `StrEnum` и передавайте его элементы в API. Ключи словаря пакетного чтения совпадают с переданными именами.
