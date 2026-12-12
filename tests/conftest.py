from pathlib import Path

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"

# The test harness ships its own custom_components package; add ours to it.
import custom_components  # noqa: E402

_ours = str(Path(__file__).resolve().parent.parent / "custom_components")
if _ours not in custom_components.__path__:
    custom_components.__path__.append(_ours)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield
