---
title: Django-GC
sidebar_label: Главная
slug: /
sidebar_position: 1
---

<Since v="1.0.1" />

## Что такое Django-GC

Django-GC хранит типизированные runtime-настройки в базе и использует общий кэш, если он настроен. Прикладной код не читает значение через ORM. Проект владеет ключами; этот пакет — механизм.

Это не замена `django.conf.settings`. Статические настройки деплоя остаются в Django settings. Пакет нужен для значений, которые оператор меняет в runtime: флаги, лимиты, ротируемые секреты и похожие ручки.

## Обзор

- [Начало работы](./getting-started.md) — установка, `INSTALLED_APPS`, первые definitions.
- [Как это работает](./how-it-works.md) — снимок, lock, разбор и путь чтения.
- [Definitions](./definitions.md) — `CategoryDefinition`, `SettingDefinition` и `initialize_global_configs`.
- [Типы](./types.md) — каждый `SettingType` и формат хранения.
- [Admin](./admin.md) — стандартный `ModelAdmin`, read-only ключи и формы.
- [История](./history.md) — история Django Admin через `LogEntry`.
- [Кэш](./cache.md) — ключи Django cache, readiness и lock.
- [Настройки и проверки](./settings-and-checks.md) — settings, ключ шифрования, необязательный Celery.
- [Справочник API](./api-reference.md) — публичные функции, классы и исключения.

## Требования

| Python | Минимальная версия Django |
|---|---|
| 3.12, 3.13, 3.14 | 6.0.11 |
| 3.15 | 6.1.4 |

<Changed v="1.2.11" />

Версии Django 6.1–6.1.3 исключены из зависимостей из-за уязвимостей. Для ветки 6.1 требуется 6.1.4 или новее. Матрица CI проверяет исправленные минимальные версии и lock-файл для всех поддерживаемых версий Python.

CI запускает весь набор тестов на закреплённой и минимальной версиях Django для каждого Python.
[Руководство по обновлению и эксплуатации](./operations.md) описывает переход на 1.2.7.

Celery необязателен и нужен только для периодического refresh:

```bash
pip install 'django-gc[celery]'
```
