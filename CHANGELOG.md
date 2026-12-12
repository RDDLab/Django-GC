# Changelog

All notable changes to **Django-GC** are documented in this file.

## [Unreleased]

## [1.2.11] — 2026-12-12

### Fixed

- Require security-patched Django versions: 6.0.11 or newer, excluding
  6.1 through 6.1.3; Python 3.15 requires 6.1.4 or newer. Refresh the
  locked Django version and use the patched minimums in the test matrix.
  Keep dependency auditing enabled for Python 3.12–3.15.

- Apply owner view and change permissions to project-declared keys claimed
  through `setting_keys` when filtering the admin catalog. Hidden keys stay
  hidden in search and category results; change-only grants apply only to
  editable keys when the operator also holds the global change permission.

## [1.2.10] — 2026-12-12

### Added

- Let a configuration provider claim project-declared settings through `setting_keys`.
  The project declares their metadata in `GLOBAL_CONFIG_DEFINITIONS` and the provider
  applies validation, access controls, initialization and editor hooks.

## [1.2.9] — 2026-12-11

### Added

- Attach an optional `value_converter` to a project or provider `SettingDefinition` to convert a stored
  value during `initialize_global_configs`. The conversion and metadata changes commit together, provider
  validation and write rules still apply, and the cache refreshes after commit. This supports changes to
  choice types and to the contents of stored JSON without a separate project command.

## [1.2.8] — 2026-12-11

### Added

- Accept `ProviderDefinition` alongside `SettingDefinition` in `GLOBAL_CONFIG_DEFINITIONS`. A single list can
  declare project keys and attach library catalogs with their validation, permissions, editors and initialization.
- Export `GlobalConfigRegistryService` for catalog assembly, owner lookup, alias resolution and authorization.
  Existing `GLOBAL_CONFIG_PROVIDERS` configurations and registry function imports continue to work.

## [1.2.7] — 2026-12-11

### Added

- Export `GlobalConfigService` and `get_values(*keys)` for typed batch reads through the same runtime
  service as `get_value(key)`. The service continues to accept `keys=[...]` and `use_cache=False`.

### Changed

- Cache every declared setting and the snapshot marker for 300 seconds. A shared-cache lookup reads
  only the requested keys in one call. If any entry is missing, rebuild the full snapshot under the
  existing lease and retry the requested keys. Existing entries written without a TTL are refreshed on read.
- Resolve legacy names through a cached alias index. Rebuild the index when Django settings change.
- Serve deployed documentation on the internal port 8080 of the container on `docs_net`.
- Serve the first version in the documentation version list in production and local preview.
  Keep one set of English and Russian guides per release.

### Fixed

- Reuse a concurrent refill only after a full snapshot publication. Updating one setting separately
  cannot satisfy a full refresh requested by a cache miss.
- Update the documentation dependencies to `cross-spawn` 7.1.2 and `css-what` 8.1.0 to resolve the
  npm audit findings.

## [1.1.6] — 2026-11-26

### Fixed

- Read settings directly from the database with Django's local-memory or dummy cache.
  Snapshot refreshes are skipped in this mode so each worker reads current values.

### Changed

- Scan the release revision, then verify that it is the current head of `main` and that
  its latest test workflow succeeded. Release and documentation deployment reuse
  existing test results.

## [1.1.5] — 2026-11-26

### Added

- Support Python 3.15 with Django 6.1.3 and later. Verify Django 6.0 and locked Django on Python 3.12–3.14.
- Add hosted CI with source and dependency scans, package and bilingual documentation builds, and SSH deployment of the documentation.

- Providers connect categories, setting definitions, validation, access rules and protected editors owned by integrating projects and libraries.
- Add the explicit `initialize_global_configs` command. It creates missing keys and categories, moves values from declared `previous_keys` and preserves existing canonical values.
- Add typed writes, fresh reads of one or several keys, and ordered locks for settings updated in a transaction.
- Package the standard Django Admin templates and translated setting metadata.
- Ship English and Russian translation catalogs for admin labels, form validation, and initialization messages.

### Changed

- Validate new keys as `<namespace>.<snake_case>` and detect conflicts in namespaces, categories and keys.
- Show the active definitions in the settings catalog. Retired keys stay in the database for rollback and are excluded from the runtime cache.
- Allow lists and scalar values in JSON fields. Protect read-only metadata and mask secrets in the admin.
- Combine provider view and edit permissions with Django Admin permissions. Execute owner signal handlers in the model save transaction.
- Export the runtime API for use from settings before Django loads the models.
- Document cache reads, typed writes, provider hooks, and initialization in English docstrings.

### Fixed

- Recognize unchanged numeric values in the standard settings form.

### Removed

- Remove automatic initialization on `post_migrate`. Run `initialize_global_configs` after migrating the schema and when definitions change.

## [1.1.4] — 2026-09-11

### Changed

- `GlobalConfigCategory` now persists only its numeric ID. Category names and
  codes are code-owned presentation metadata resolved from
  `GLOBAL_CONFIG_CATEGORIES`.
- Django Admin now shows category codes and names as resolved read-only values;
  category filters and searches use the project definitions without persisting
  their presentation metadata.
- Initialization now raises an explicit `KeyError` when a
  `SettingDefinition.category_id` is missing from
  `GLOBAL_CONFIG_CATEGORIES`.

### Removed

- Removed the persisted `code`, `name`, `created_at`, and `updated_at`
  fields from `GlobalConfigCategory`. Migration `0002` removes the columns.

## [1.0.3] — 2026-09-06

### Changed

- Saving one `GlobalConfig` now refreshes only that typed cache entry under the
  shared refresh lock. Full snapshot rebuilds remain dedicated to cache misses,
  initialization, and the optional periodic task.

### Fixed

- An invalid or missing unrelated setting no longer prevents a successfully
  saved value from reaching cache through the post-commit callback.

## [1.0.2] — 2026-08-22

### Changed

- Physical table names are now `global_configs` and `global_config_categories`.
  The initial migration and docs match the model `db_table` values.

## [1.0.1] — 2026-08-22

### Added

- Initial library extract from the CPA GlobalConfig app: typed runtime keys,
  database-backed values, a full cache snapshot, initialization from project
  definitions, and stock Django Admin.
- Package metadata, Ruff, pre-commit, and pytest layout aligned with Django-Chassis.
- Single `GLOBAL_CONFIG_ENCRYPTION_KEY` setting for `SECURE` values. Categories,
  keys, and this encryption key are declared in the Django project's settings.

[1.1.4]: https://github.com/RDDLab/Django-GlobalConfig/releases/tag/1.1.4
[1.0.3]: https://github.com/RDDLab/Django-GlobalConfig/releases/tag/1.0.3
[1.0.2]: https://github.com/RDDLab/Django-GlobalConfig/releases/tag/1.0.2
[1.0.1]: https://github.com/RDDLab/Django-GlobalConfig/releases/tag/1.0.1

[Unreleased]: https://github.com/RDDLab/Django-GlobalConfig/compare/1.2.11...HEAD
[1.2.11]: https://github.com/RDDLab/Django-GlobalConfig/compare/1.2.10...1.2.11
[1.2.10]: https://github.com/RDDLab/Django-GlobalConfig/compare/1.2.9...1.2.10
[1.2.9]: https://github.com/RDDLab/Django-GlobalConfig/compare/1.2.8...1.2.9
[1.2.8]: https://github.com/RDDLab/Django-GlobalConfig/compare/1.2.7...1.2.8
[1.2.7]: https://github.com/RDDLab/Django-GlobalConfig/compare/1.1.6...1.2.7
[1.1.6]: https://github.com/RDDLab/Django-GlobalConfig/compare/1.1.5...1.1.6
[1.1.5]: https://github.com/RDDLab/Django-GlobalConfig/compare/1.1.4...1.1.5
