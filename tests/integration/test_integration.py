import copy
from unittest.mock import AsyncMock, patch

from conftest import STATE
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.meraki_espresso.api import CannotConnect, InvalidAuth, validate_url
from custom_components.meraki_espresso.const import DOMAIN


async def test_config_flow_and_duplicate(hass, client):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data={"url": "http://app.local", "token": "synthetic"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["url"] == "http://app.local"
    entry = MockConfigEntry(domain=DOMAIN, data=result["data"], unique_id="synthetic-instance")
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=result["data"]
    )
    assert result["type"] is FlowResultType.ABORT


async def test_auth_and_connection_errors(hass, client):
    for error, expected in [(InvalidAuth(), "invalid_auth"), (CannotConnect(), "cannot_connect")]:
        client.state.side_effect = error
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}, data={"url": "http://app.local", "token": "synthetic"}
        )
        assert result["errors"]["base"] == expected


async def test_entities_push_event_and_unload(hass, client):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="synthetic-instance", data={"url": "http://app.local", "token": "synthetic"}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.meraki_espresso_cup_weight").state == "12.3"
    assert hass.states.get("binary_sensor.meraki_espresso_brewing").state == "on"
    assert hass.states.get("sensor.meraki_espresso_group_head_cache_reading") is None
    coordinator = hass.data[DOMAIN][entry.entry_id]
    state = copy.deepcopy(STATE)
    state.update(
        recording=False,
        status="Shot saved",
        last_saved="synthetic-shot.jsonl",
        count=1,
        last_shot={"stop_elapsed": 30, "settled_yield": 36.4, "recipe": {"name": "Synthetic"}},
    )
    coordinator.async_set_updated_data(state)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.meraki_espresso_last_shot_settled_yield").state == "36.4"
    assert hass.states.get("sensor.meraki_espresso_cup_weight").state == "unavailable"
    assert hass.states.get("event.meraki_espresso_shot_saved").attributes["event_type"] == "shot_saved"
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.meraki_espresso_start_recording"}, blocking=True
    )
    client.action.assert_awaited_once_with("start")
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.entry_id not in hass.data[DOMAIN]


async def test_url_rejects_embedded_credential():
    import pytest

    with pytest.raises(ValueError):
        validate_url("http://user:secret@app.local")
    with pytest.raises(ValueError):
        validate_url("http://app.local/path?token=secret")


async def test_reauthentication(hass, client):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="synthetic-instance", data={"url": "http://app.local", "token": "old"}
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reauth", "entry_id": entry.entry_id}, data=entry.data
    )
    assert result["step_id"] == "reauth_confirm"
    with patch("homeassistant.config_entries.ConfigEntries.async_reload", AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"token": "replacement"})
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["token"] == "replacement"


async def test_http_push_transport(aiohttp_server, socket_enabled):
    import aiohttp
    from aiohttp import web

    from custom_components.meraki_espresso.api import AppClient

    async def handler(request):
        if request.headers.get("Authorization") != "Bearer synthetic":
            return web.Response(status=403)
        return web.json_response(STATE)

    async def events(request):
        if request.headers.get("Authorization") != "Bearer synthetic":
            return web.Response(status=403)
        import json

        return web.Response(
            body=b"data: " + json.dumps(STATE).encode() + b"\n\n",
            headers={"Content-Type": "text/event-stream"},
        )

    app = web.Application()
    app.router.add_get("/state", handler)
    app.router.add_get("/events", events)
    app.router.add_post("/start", handler)
    server = await aiohttp_server(app)
    async with aiohttp.ClientSession() as session:
        client = AppClient(session, str(server.make_url("")).rstrip("/"), "synthetic")
        assert (await client.state())["version"] == "0.4.1"
        await client.action("start")
        pushed = [data async for data in client.events()]
        assert pushed == [STATE]
        import pytest

        with pytest.raises(InvalidAuth):
            await AppClient(session, str(server.make_url("")).rstrip("/"), "wrong").state()
