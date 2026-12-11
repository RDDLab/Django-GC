import json
from dataclasses import replace
from io import StringIO
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.test import TestCase, override_settings

from django_gc import ProviderDefinition, SettingType, get_value
from django_gc.exceptions import GlobalConfigValueError
from django_gc.models import GlobalConfig
from django_gc.services import GlobalConfigInitializationService, GlobalConfigRegistryService
from django_gc.signals.callbacks import refresh_global_configs_cache_safely
from tests.definitions import TEST_DEFINITIONS
from tests.provider import ExampleProvider


THEME = TEST_DEFINITIONS[5]


def convert_theme(value: str | None) -> str | None:
    """
    Convert a historical theme name and preserve a previously converted theme ID.
    """
    return {'dark': '1', 'light': '2'}.get(value, value) if value is not None else None


class GlobalConfigValueConversionTestCase(TestCase):
    """
    Exercise declared conversions, their validation, and repeat initialization.
    """

    def test_command_converts_existing_choice_and_metadata_together(self) -> None:
        """
        Convert an operator's theme without resetting it and refresh the full cache after commit.
        """
        theme = GlobalConfig.objects.get(pk=THEME.key)
        theme.value = 'light'
        theme.save(update_fields=['value'])
        definition = replace(THEME, value_type=SettingType.INTEGER_CHOICES, default_value=1,
                             variables={'Dark': 1, 'Light': 2}, value_converter=convert_theme)

        with override_settings(GLOBAL_CONFIG_DEFINITIONS=[definition]):
            with self.captureOnCommitCallbacks() as callbacks:
                call_command('initialize_global_configs', stdout=StringIO())
            self.assertEqual(callbacks, [refresh_global_configs_cache_safely])
            theme.refresh_from_db()
            self.assertEqual(theme.value_type, SettingType.INTEGER_CHOICES)
            self.assertEqual(theme.variables, definition.variables)
            self.assertEqual(get_value(THEME.key, use_cache=False), 2)

            updated_at = theme.updated_at
            GlobalConfigInitializationService().initialize()
            theme.refresh_from_db()
            self.assertEqual(theme.updated_at, updated_at)

    def test_converts_alias_only_when_canonical_value_is_missing(self) -> None:
        """
        Import the alias with its new type and leave the old row and subsequent edits intact.
        """
        definition = replace(THEME, key='platform.display_theme', previous_keys=[str(THEME.key)],
                             default_value=2, value_type=SettingType.INTEGER_CHOICES,
                             variables={'Dark': 1, 'Light': 2}, value_converter=convert_theme)

        with override_settings(GLOBAL_CONFIG_DEFINITIONS=[definition]):
            GlobalConfigInitializationService().initialize()
            self.assertEqual(get_value(definition.key, use_cache=False), 1)
            canonical = GlobalConfig.objects.get(pk=definition.key)
            canonical.value = '2'
            canonical.save(update_fields=['value'])
            GlobalConfigInitializationService().initialize()
            self.assertEqual(get_value(definition.key, use_cache=False), 2)

        self.assertEqual(GlobalConfig.objects.get(pk=THEME.key).value, 'dark')

    def test_new_value_uses_its_default_without_conversion(self) -> None:
        """
        Initialize a new key even when its converter only accepts existing stored values.
        """
        def unexpected_conversion(value: str | None) -> str | None:
            """
            Fail if initialization calls the converter without an existing row.
            """
            raise AssertionError(f'Unexpected conversion: {value!r}')

        definition = replace(THEME, key='platform.new_theme', value_converter=unexpected_conversion)
        with override_settings(GLOBAL_CONFIG_DEFINITIONS=[definition]):
            GlobalConfigInitializationService().initialize()
            self.assertEqual(get_value(definition.key, use_cache=False), 'dark')

    def test_parse_failure_rolls_back_prior_conversions(self) -> None:
        """
        Reject invalid output, roll back an earlier write and leave the cache untouched.
        """
        theme = replace(THEME, value_type=SettingType.INTEGER, value_converter=convert_theme)
        optional_note = replace(TEST_DEFINITIONS[3], value_type=SettingType.JSON, value_converter=lambda _: '{')

        with (
            override_settings(GLOBAL_CONFIG_DEFINITIONS=[theme, optional_note]),
            self.captureOnCommitCallbacks() as callbacks,
            self.assertRaisesRegex(GlobalConfigValueError, 'platform.optional_note')
        ):
            GlobalConfigInitializationService().initialize()

        self.assertEqual(callbacks, [])
        stored_theme = GlobalConfig.objects.get(pk=THEME.key)
        self.assertEqual(stored_theme.value, 'dark')
        self.assertEqual(stored_theme.value_type, SettingType.STRING_CHOICES)

    def test_converter_runs_for_json_without_a_type_change(self) -> None:
        """
        Update a legacy JSON object under the same type and preserve the converted object on replay.
        """
        key = 'platform.scopes'
        definition = replace(THEME, key=key, default_value='{"login": 1}', value_type=SettingType.JSON)

        def convert_scopes(value: str | None) -> str | None:
            """
            Replace the legacy login key if present.
            """
            if value is None:
                return None
            scopes = json.loads(value)
            if 'login' in scopes:
                scopes['1'] = scopes.pop('login')
            return json.dumps(scopes)

        with override_settings(GLOBAL_CONFIG_DEFINITIONS=[definition]):
            GlobalConfigInitializationService().initialize()
        with override_settings(GLOBAL_CONFIG_DEFINITIONS=[replace(definition, value_converter=convert_scopes)]):
            GlobalConfigInitializationService().initialize()
            GlobalConfigInitializationService().initialize()
            self.assertEqual(get_value(key, use_cache=False), {'1': 1})

    def test_protected_provider_still_requires_authorization_and_valid_values(self) -> None:
        """
        Keep the owning provider's authorization and validation when a converter is configured.
        """
        registration = ProviderDefinition(provider='tests.provider.ExampleProvider', category_ids={'general': 30})
        definitions = ExampleProvider().get_definitions(category_ids=registration.category_ids)
        key = 'example.limit'

        with override_settings(GLOBAL_CONFIG_DEFINITIONS=[registration]):
            GlobalConfigInitializationService().initialize()
            converted = replace(definitions[0], value_converter=lambda _: '11')
            with patch.object(ExampleProvider, 'get_definitions', return_value=[converted, definitions[1]]):
                with self.assertRaises(PermissionDenied):
                    GlobalConfigInitializationService().initialize()
                with (
                    GlobalConfigRegistryService().authorize_changes(keys=[key]),
                    self.assertRaisesRegex(ValueError, 'Invalid limit')
                ):
                    GlobalConfigInitializationService().initialize()
            self.assertEqual(get_value(key, use_cache=False), 7)

    def test_converter_cannot_overwrite_a_read_only_value(self) -> None:
        """
        Reject a storage change to an existing read-only setting.
        """
        definition = replace(TEST_DEFINITIONS[4], value_converter=lambda _: 'False')
        with override_settings(GLOBAL_CONFIG_DEFINITIONS=[definition]), self.assertRaises(PermissionDenied):
            GlobalConfigInitializationService().initialize()

    def test_secure_values_are_excluded_from_conversion(self) -> None:
        """
        Refuse to pass a secure stored value to a converter.
        """
        definition = replace(TEST_DEFINITIONS[2], value_converter=lambda _: 'plaintext')
        with override_settings(GLOBAL_CONFIG_DEFINITIONS=[definition]), self.assertRaisesRegex(ValueError, 'SECURE'):
            GlobalConfigInitializationService().initialize()
