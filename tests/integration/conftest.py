import copy
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parents[2]))

STATE = {
    "version": "0.6.0",
    "instance_id": "synthetic-instance",
    "recording": True,
    "status": "Brewing",
    "age": 0.1,
    "live": {"weight": 12.3, "boiler": 99, "group": 77, "brewing": True},
    "flow": 1.4,
    "target": 92,
    "count": 0,
    "last_saved": None,
    "last_shot": None,
}


@pytest.fixture(autouse=True)
def enable_integration(enable_custom_integrations):
    yield


@pytest.fixture
def client():
    import asyncio

    from custom_components.meraki_espresso.api import AppClient

    fake = AsyncMock(spec=AppClient)
    fake.state.return_value = copy.deepcopy(STATE)

    async def events():
        await asyncio.Event().wait()
        yield {}

    fake.events = events
    with (
        patch("custom_components.meraki_espresso.AppClient", return_value=fake),
        patch("custom_components.meraki_espresso.config_flow.AppClient", return_value=fake),
    ):
        yield fake
