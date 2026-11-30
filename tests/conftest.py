import pytest

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def no_lan_discovery():
    """Tests never broadcast on the real network; tree tests patch in their own results."""
    from unittest.mock import AsyncMock, patch
    with patch("custom_components.showhome.tree.discover", new=AsyncMock(return_value={})) as d:
        yield d


@pytest.fixture(autouse=True)
def no_panel():
    """The sidebar panel needs the frontend; tests of the panel API set it up themselves."""
    from unittest.mock import AsyncMock, patch
    with patch("custom_components.showhome.async_setup_panel", new=AsyncMock()) as p:
        yield p
