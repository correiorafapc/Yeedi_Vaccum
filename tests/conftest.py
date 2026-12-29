"""Fixtures for the Yeedi tests."""

# homeassistant has to be imported first, as it replaces some modules
import homeassistant  # noqa: F401
import pytest

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading the yeedi custom component."""
    return
