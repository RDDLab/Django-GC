---
title: Definitions
sidebar_position: 4
---

<Since v="1.0.1" />
<Changed v="1.1.4" />

The library does not ship product keys. The Django app declares categories
and keys in project `settings`, together with `GLOBAL_CONFIG_ENCRYPTION_KEY`.

Categories are code-owned presentation metadata. `GlobalConfigCategory`
persists only the numeric `SettingDefinition.category_id`, and
`GlobalConfig` keeps its foreign key to that row. Admin resolves category
codes and display names from `GLOBAL_CONFIG_CATEGORIES`. Declare the catalog
with `CategoryDefinition` entries; no category Enum is required.

Keep keys in a project `StrEnum`. Use the same member in `SettingDefinition`,
`get_value()`, and `set_value()`.

```python
from enum import StrEnum

from django_gc import CategoryDefinition, SettingDefinition, SettingType


class SettingKey(StrEnum):
    MAINTENANCE_ENABLED = 'platform.maintenance_enabled'


GLOBAL_CONFIG_CATEGORIES = [
    CategoryDefinition(id=1, code='platform', name='Platform'),
]

GLOBAL_CONFIG_DEFINITIONS = [
    SettingDefinition(
        key=SettingKey.MAINTENANCE_ENABLED,
        description='Maintenance mode',
        default_value=False,
        value_type=SettingType.BOOLEAN,
        category_id=1,
        nullable=False,
        is_read_only=False,
        variables=None,
        is_always_update=False,
    ),
]
```

## Synchronization

<Changed v="1.1.5" />

The explicit command `python manage.py initialize_global_configs` calls `GlobalConfigInitializationService.initialize()`:

- create missing numeric category rows
- create missing keys with the declared default
- update metadata on existing keys: description, type, category, nullable, read-only, `is_always_update`
- update `variables` only when `is_always_update` is true for a choice type
- preserve a live `value` unless its definition declares a conversion
- reject a key whose numeric category is absent from `GLOBAL_CONFIG_CATEGORIES`
- schedule one cache refresh after commit

New keys cannot be created through `save()` or Admin. They appear only from definitions.

## Library-owned configuration

<Since v="1.1.5" />
<Changed v="1.2.8" />

Libraries expose keys and validation through a configuration service that implements `ConfigurationProvider`. Put its `ProviderDefinition` beside the project's `SettingDefinition` entries in `GLOBAL_CONFIG_DEFINITIONS`. GC owns the database values and the shared Admin catalog.

```python
from django_gc import ProviderDefinition

GLOBAL_CONFIG_DEFINITIONS = [
    # Project SettingDefinition entries go here.
    ProviderDefinition(
        provider='your_library.services.RuntimeConfigurationService',
        category_ids={'general': 10}
    )
]
```

Subclass `django_gc.providers.ConfigurationProvider`. Declare a unique `namespace`, category codes and names, and `get_definitions(category_ids=...)`. Keys must start with `namespace.`. Category IDs belong to the project and must be unique positive small integers. Duplicate keys, namespaces, IDs or codes and incomplete category mappings fail explicitly. To switch from `GLOBAL_CONFIG_PROVIDERS`, move each registration into `GLOBAL_CONFIG_DEFINITIONS` once. The existing provider path and category IDs remain valid.

`validate(key=..., value=...)` checks typed values. `initial_value(key=..., default=...)` imports an old value only when that GC key does not exist; repeat initialization preserves live values. `protected=True` denies ordinary model/API writes outside an owner-authorized change. `change_view(admin_site=..., request=..., key=...)` supplies the owner's editor at the GC URL, after normal GC permissions are checked. The owner must additionally enforce its own permissions and confirmation workflow.

`get_value(key, use_cache=False)` reads the authoritative database value inside a protected transaction. `set_typed_value(key=..., value=...)` serializes typed values and runs owner validation. `GlobalConfigService.lock_values(keys=...)` locks existing keys in stable order inside the owner's transaction before checking a preview revision. After verifying a confirmed operation, trusted owner code uses `django_gc.registry.authorize_changes(keys=[...])` around its write. This context is a trusted-code boundary, not user authorization. `QuerySet.update()`, bulk SQL and database credentials remain trusted administrative boundaries and must not be exposed as configuration endpoints.

JSON forms preserve lists and scalar values. `GlobalConfigForm.typed_value()` returns the validated typed value without saving. A provider using protected=True must authorize its own confirmed operation before writing; providers with direct saves may use ordinary forms. Credentials, policies with relationships/lifecycle, and protocol state stay domain entities. Startup dependencies, installed apps, backends and encryption/bootstrap secrets remain Django settings.

## Project-defined settings with a provider

<Since v="1.2.10" />

List the canonical keys in `ConfigurationProvider.setting_keys` and declare
their DTOs directly in `GLOBAL_CONFIG_DEFINITIONS`. The provider can use
the empty default `get_definitions()` when the project declares all its keys.
The registry requires each claimed key to use the provider namespace and
one of its assigned categories. Validation, write authorization and custom
editors use the same provider as they would for a provider-supplied definition.

```python
# catalog/services.py
from django_gc.providers import ConfigurationProvider


class CatalogConfigurationService(ConfigurationProvider):
    namespace = 'catalog'
    categories = {'limits': 'Catalog limits'}
    setting_keys = frozenset({'catalog.page_size'})


# settings.py
from django_gc import ProviderDefinition, SettingDefinition, SettingType

GLOBAL_CONFIG_DEFINITIONS = [
    ProviderDefinition(provider='catalog.services.CatalogConfigurationService', category_ids={'limits': 30}),
    SettingDefinition(
        key='catalog.page_size', description='Page size', default_value=25,
        value_type=SettingType.INTEGER, category_id=30
    )
]
```

## Canonical names and explicit renames

<Changed v="1.1.5" />

New keys match `^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$`, for example `project.name`. Declare `previous_keys=['project-name']` on the new `SettingDefinition`, then run `uv run python manage.py initialize_global_configs` before starting the application. An existing canonical value always wins. If it is missing, initialization copies the stored previous value, including SECURE ciphertext without double encryption. Only when no previous row exists does `initial_value/default_value` apply.

Conflicting source rows or overlapping names fail explicitly. A source must match the declared type unless the definition supplies a converter. Previous rows remain for rollback, are hidden from the catalog and excluded from the active cache snapshot. Public reads, writes and locks resolve aliases before cache access and owner authorization. Direct SQL remains a trusted administrative boundary.

## Converting stored values

<Since v="1.2.9" />

Set `value_converter` on a project or provider `SettingDefinition` when changing the type of an existing
key or the structure of its JSON value. The function receives the stored text (or `None`) and returns
text in the destination format (or `None` for an empty nullable value). Return an already converted value
unchanged because initialization may run more than once. Fresh settings with no source row use their
default or the provider's `initial_value`.

```python
from django_gc import SettingDefinition, SettingType


def convert_theme(value: str | None) -> str | None:
    if value is None:
        return None
    return {'light': '1', 'dark': '2'}.get(value, value)


theme = SettingDefinition(
    key='platform.theme',
    description='Theme',
    default_value=1,
    value_type=SettingType.INTEGER_CHOICES,
    category_id=1,
    variables={'Light': 1, 'Dark': 2},
    is_always_update=True,
    value_converter=convert_theme
)
```

Run `uv run python manage.py initialize_global_configs` to apply the conversion. Initialization uses the
canonical row first and looks for a declared previous key only if the canonical row is missing. The
converted value must parse as the new type. The read-only guard, owner validation and protected-provider
authorization still apply to writes. A failed conversion rolls back synchronization. The cache refreshes
after commit. Converters involving `SECURE` are unsupported.

## Owner permissions and atomic saves

<Changed v="1.1.5" />

`has_view_permission(request=...)` and `has_change_permission(request=...)` add owner restrictions to normal GC model permissions. Defaults allow the standard GC permission decision. They do not grant access on their own. `GlobalConfig.save()` is atomic, so owner pre_save/post_save receivers can persist an activation snapshot and diagnostics with the desired value. Cache callbacks still run after commit. GC does not import domain libraries or require their policy workflow.
