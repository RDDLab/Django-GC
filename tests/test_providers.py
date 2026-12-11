from dataclasses import replace

from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.test import TestCase, override_settings

from django_gc import (
    CategoryDefinition,
    ProviderDefinition,
    SettingDefinition,
    SettingType,
    get_value,
    set_typed_value,
    set_value
)
from django_gc.conf import get_category_definitions, get_setting_definitions
from django_gc.forms import GlobalConfigForm
from django_gc.models import GlobalConfig
from django_gc.registry import authorize_changes, get_provider
from django_gc.services import GlobalConfigInitializationService, GlobalConfigRegistryService
from tests.settings import TEST_DEFINITIONS

REGISTRATION = ProviderDefinition(provider='tests.provider.ExampleProvider', category_ids={'general': 30})
DIRECT_REGISTRATION = ProviderDefinition(provider='tests.provider.DirectExampleProvider', category_ids={'general': 30})
DIRECT_LIMIT = SettingDefinition(
    key='example.limit', description='Limit', default_value=4, category_id=30,
    value_type=SettingType.INTEGER, previous_keys=['example.LEGACY_LIMIT']
)


@override_settings(GLOBAL_CONFIG_PROVIDERS=[REGISTRATION])
class ConfigurationProvidersTestCase(TestCase):
    """
    Verify how registered providers join the shared catalog and protect writes using their own rules.
    """

    def setUp(self) -> None:
        GlobalConfigInitializationService().initialize()

    def test_collects_project_and_library_definitions(self) -> None:
        """
        Check that the configured provider contributes its namespaced keys and uses the category ID assigned
        by the project.
        """
        self.assertIn('example.limit', {str(item.key) for item in get_setting_definitions()})
        category = next(item for item in get_category_definitions() if item.id == 30)
        self.assertEqual(category.code, 'example.general')
        self.assertIsNotNone(get_provider(key='example.limit'))
        self.assertIsNone(get_provider(key='example.unknown'))

    def test_rejects_category_collisions(self) -> None:
        """
        Reject a provider category that uses a numeric ID already assigned by the project.
        """
        with (
            override_settings(GLOBAL_CONFIG_CATEGORIES=[CategoryDefinition(id=30, code='project', name='Project')]),
            self.assertRaises(ImproperlyConfigured),
        ):
            get_setting_definitions()

    def test_rejects_incomplete_category_mapping(self) -> None:
        """
        Report a configuration error when the registration does not assign all of the provider's category
        codes.
        """
        with override_settings(GLOBAL_CONFIG_PROVIDERS=[ProviderDefinition(
            provider='tests.provider.ExampleProvider', category_ids={}
        )]), self.assertRaises(ImproperlyConfigured):
            get_category_definitions()

    def test_preserves_imported_and_live_values(self) -> None:
        """
        Verify that provider initialization supplies the first value and preserves a later authorized
        update.
        """
        self.assertEqual(get_value('example.limit', use_cache=False), 7)
        with authorize_changes(keys=['example.limit']):
            set_typed_value(key='example.limit', value=9)
        GlobalConfigInitializationService().initialize()
        self.assertEqual(get_value('example.limit', use_cache=False), 9)

    def test_protected_writes_require_owner_authorization(self) -> None:
        """
        Verify that the two public update functions and a direct model save reject unauthorized protected
        writes.
        """
        with self.assertRaises(PermissionDenied):
            set_value('example.limit', '8')
        with self.assertRaises(PermissionDenied):
            set_typed_value(key='example.limit', value=8)
        config = GlobalConfig.objects.get(pk='example.limit')
        config.value = '8'
        with self.assertRaises(PermissionDenied):
            config.save(update_fields=['value'])
        self.assertEqual(get_value('example.limit', use_cache=False), 7)

    def test_authorization_is_scoped_and_validated(self) -> None:
        """
        Check that authorization applies only to the selected key and does not bypass provider validation.
        """
        with authorize_changes(keys=['example.limit']):
            with self.assertRaises(ValueError):
                set_typed_value(key='example.limit', value=11)
            with self.assertRaises(PermissionDenied):
                set_typed_value(key='example.origins', value=['https://example.test'])
        with self.assertRaises(PermissionDenied):
            set_typed_value(key='example.limit', value=8)

    def test_json_lists_round_trip_and_empty_list_is_valid_form_value(self) -> None:
        """
        Round-trip a provider-owned JSON list and verify that the standard form also accepts an empty list.
        """
        with authorize_changes(keys=['example.origins']):
            set_typed_value(key='example.origins', value=['https://example.test'])
        self.assertEqual(get_value('example.origins', use_cache=False), ['https://example.test'])
        config = GlobalConfig.objects.get(pk='example.origins')
        form = GlobalConfigForm(data={'value': '[]'}, instance=config)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.typed_value(), [])


@override_settings(GLOBAL_CONFIG_DEFINITIONS=[*TEST_DEFINITIONS, REGISTRATION])
class UnifiedConfigurationCatalogTestCase(TestCase):
    """
    Exercise an inline provider registration alongside direct settings.
    """

    def test_inline_catalog_preserves_ownership_aliases_and_initialization(self) -> None:
        """
        Initialize project and provider keys together and keep owner checks when writing through an alias.
        """
        GlobalConfigInitializationService().initialize()
        registry = GlobalConfigRegistryService()
        self.assertIn('platform.pagination_size', {str(item.key) for item in get_setting_definitions()})
        category = next(item for item in get_category_definitions() if item.id == 30)
        self.assertEqual(category.code, 'example.general')
        self.assertIsNotNone(registry.get_provider(key='example.LEGACY_LIMIT'))
        self.assertEqual(get_value('example.limit', use_cache=False), 7)
        with self.assertRaises(PermissionDenied):
            set_typed_value(key='example.LEGACY_LIMIT', value=8)
        with registry.authorize_changes(keys=['example.LEGACY_LIMIT']):
            with self.assertRaises(ValueError):
                set_typed_value(key='example.limit', value=11)
            set_typed_value(key='example.limit', value=8)
        self.assertEqual(get_value('example.LEGACY_LIMIT', use_cache=False), 8)

    @override_settings(GLOBAL_CONFIG_PROVIDERS=[REGISTRATION])
    def test_duplicate_registration_across_settings_is_rejected(self) -> None:
        """
        Reject a namespace registered in both the unified and legacy settings lists.
        """
        with self.assertRaisesMessage(ImproperlyConfigured, 'Duplicate or empty GlobalConfig namespace'):
            get_setting_definitions()


class ProjectDefinedProviderSettingsTestCase(TestCase):
    """
    Verify that a provider can own an explicitly declared project setting.
    """

    @override_settings(GLOBAL_CONFIG_DEFINITIONS=[
        *TEST_DEFINITIONS, DIRECT_REGISTRATION, DIRECT_LIMIT,
        replace(DIRECT_LIMIT, key='example.unclaimed', previous_keys=[])
    ])
    def test_project_declared_limit_uses_its_owner(self) -> None:
        """
        Preserve the declared default and apply owner authorization and validation through an alias.
        """
        GlobalConfigInitializationService().initialize()
        self.assertEqual(get_value('example.limit', use_cache=False), 4)
        self.assertIsNotNone(get_provider(key='example.LEGACY_LIMIT'))
        self.assertIsNone(get_provider(key='example.unclaimed'))
        with self.assertRaises(PermissionDenied):
            set_typed_value(key='example.limit', value=8)
        with authorize_changes(keys=['example.LEGACY_LIMIT']):
            with self.assertRaises(ValueError):
                set_typed_value(key='example.limit', value=11)
            set_typed_value(key='example.limit', value=8)
        self.assertEqual(get_value('example.LEGACY_LIMIT', use_cache=False), 8)

    @override_settings(GLOBAL_CONFIG_DEFINITIONS=[*TEST_DEFINITIONS, DIRECT_REGISTRATION])
    def test_rejects_an_undeclared_claim(self) -> None:
        """
        Fail during catalog assembly when a claimed key has no direct definition.
        """
        with self.assertRaisesMessage(ImproperlyConfigured, 'without a project definition'):
            get_setting_definitions()

    @override_settings(GLOBAL_CONFIG_DEFINITIONS=[
        *TEST_DEFINITIONS, DIRECT_REGISTRATION, replace(DIRECT_LIMIT, category_id=1)
    ])
    def test_rejects_a_claim_in_another_category(self) -> None:
        """
        Fail before reading or editing a setting declared outside the owning provider's categories.
        """
        with self.assertRaisesMessage(ImproperlyConfigured, 'uses another provider category'):
            get_setting_definitions()
