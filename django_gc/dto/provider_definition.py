from dataclasses import dataclass


@dataclass(frozen=True, kw_only=True)
class ProviderDefinition:
    """
    Register a provider by its dotted class path and assign an ID to each of its category codes.

    Add this entry to GLOBAL_CONFIG_DEFINITIONS. The integrating project coordinates numeric IDs across its own
    categories and the catalogs contributed by providers.
    """

    provider: str
    category_ids: dict[str, int]
