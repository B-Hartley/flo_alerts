"""Exercise actual Home Assistant entries, services and registry with a fake Flo."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.flo_alerts import DOMAIN, api
from custom_components.flo_alerts.diagnostics import async_get_config_entry_diagnostics

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")
ITEM = {
    "id": "event",
    "locationId": "loc",
    "deviceId": "dev",
    "status": "triggered",
    "alarm": {"id": 83, "severity": "critical"},
}
FULL = {"items": [ITEM], "total": 1}
EMPTY = {"items": [], "total": 0}


@pytest.fixture
async def client(hass):
    assert await async_setup_component(hass, "http", {})
    client = AsyncMock()
    client._request.return_value = FULL
    device = SimpleNamespace(
        location_id="loc",
        mac_address="mac",
        id="dev",
        async_request_refresh=AsyncMock(),
    )
    flo = MockConfigEntry(domain="flo", data={}, state=ConfigEntryState.LOADED)
    flo.add_to_hass(hass)
    flo.runtime_data = SimpleNamespace(client=client, devices=[device])
    return client


@pytest.fixture
async def entry(hass, client):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="loc", data={"location": "loc"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def start(hass):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def test_flow(hass, client):
    form = await start(hass)
    step = hass.config_entries.flow.async_configure
    fid = form["flow_id"]
    client._request.side_effect = TimeoutError
    assert (await step(fid, {"location": "loc"}))["errors"] == {
        "base": "cannot_connect"
    }
    client._request.side_effect = None
    result = await step(fid, {"location": "loc"})
    assert result["result"].unique_id == "loc"
    await hass.async_block_till_done()
    assert (await step((await start(hass))["flow_id"], {"location": "loc"}))[
        "reason"
    ] == "already_configured"
    form = await start(hass)
    devices = hass.config_entries.async_entries("flo")[0].runtime_data.devices
    devices[0].location_id = "new"
    assert (await step(form["flow_id"], {"location": "loc"}))["errors"] == {
        "base": "invalid_location"
    }
    del hass.config_entries.async_entries("flo")[0].runtime_data
    assert (await step(form["flow_id"], {"location": "new"}))["reason"] == "no_flo"
    assert (await start(hass))["reason"] == "no_flo"


async def call(hass, action, **data):
    return await hass.services.async_call(
        DOMAIN,
        action,
        data,
        blocking=True,
        return_response=action in ("clear_alert", "get_alerts"),
    )


async def test_services(hass, client, entry):
    assert (await call(hass, "get_alerts"))["count"] == 1
    assert await async_get_config_entry_diagnostics(hass, entry) == {
        "available": True,
        "alert_count": 1,
    }
    assert hass.states.get("sensor.flo_active_alerts").state == "1"
    await call(hass, "refresh")
    with pytest.raises(ServiceValidationError):
        await call(hass, "clear_alert", alarm_id=83, event_ids=[])
    client._request.side_effect = [FULL, {}, EMPTY, FULL]
    assert not (await call(hass, "clear_alert", alarm_id=83, event_ids=["event"]))[
        "still_triggered"
    ]
    client._request.side_effect = TimeoutError
    for action, data in [
        ("get_alerts", {}),
        ("clear_alert", {"alarm_id": 83}),
        ("clear_all_alerts", {"event_ids": []}),
    ]:
        with pytest.raises(HomeAssistantError):
            await call(hass, action, **data)
    await entry.runtime_data.async_refresh()
    assert hass.states.get("sensor.flo_active_alerts").state == "unavailable"
    client._request.side_effect = None
    await entry.runtime_data.async_refresh()
    assert hass.states.get("sensor.flo_active_alerts").state == "1"
    assert await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await call(hass, "get_alerts")


async def test_bulk(hass, client, entry):
    action = "clear_all_alerts"
    with pytest.raises(ServiceValidationError):
        await call(hass, action, event_ids=[])
    with pytest.raises(HomeAssistantError) as exc:
        await call(hass, action, event_ids=["event"])
    assert exc.value.translation_key == "remaining"
    client._request.return_value = EMPTY
    await call(hass, action, event_ids=[])
    client._request.return_value = FULL
    opts = {"event_ids": ["event"], "restore_water": True}
    valve = "switch.valve"
    guard = "binary_sensor.leak"

    async def blocked(key):
        with pytest.raises(ServiceValidationError) as exc:
            await call(hass, action, **opts)
        assert exc.value.translation_key == key

    await blocked("guards")
    opts.update(valve_entity_id=valve, leak_sensor_ids=[guard])
    await blocked("leak")
    hass.states.async_set(guard, "off", {"device_class": "moisture"})
    await blocked("closed")
    hass.states.async_set(valve, "off")
    await blocked("match")
    valve = (
        er.async_get(hass)
        .async_get_or_create(
            "switch", "flo", "mac_shutoff_valve", suggested_object_id="valve"
        )
        .entity_id
    )
    opts["valve_entity_id"] = valve
    hass.states.async_set(valve, "off")
    handler = AsyncMock()
    hass.services.async_register("switch", "turn_on", handler)
    client._request.side_effect = [FULL, {}, EMPTY, EMPTY]
    await call(hass, action, **opts)
    handler.assert_awaited_once()
    assert handler.call_args.args[0].data["entity_id"] == valve


async def test_bad_pages():
    client = AsyncMock()
    for response in [
        dict(FULL, total=True),
        dict(EMPTY, total=1),
        dict(FULL, items=[ITEM, ITEM]),
        dict(FULL, total=0),
    ]:
        client._request.return_value = response
        with pytest.raises(ValueError):
            await api.active_alerts(client, "loc")
    client._request.side_effect = [
        {"items": [dict(ITEM, id=str(i))], "total": 101} for i in range(100)
    ]
    with pytest.raises(ValueError, match="limit"):
        await api.active_alerts(client, "loc")


async def test_lost_location_retries(hass, client):
    del hass.config_entries.async_entries("flo")[0].runtime_data
    entry = MockConfigEntry(domain=DOMAIN, data={"location": "loc"})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_guard_changes_during_acknowledgement(hass, client, entry):
    valve = (
        er.async_get(hass)
        .async_get_or_create(
            "switch", "flo", "mac_shutoff_valve", suggested_object_id="valve"
        )
        .entity_id
    )
    hass.states.async_set(valve, "off")
    guard = "binary_sensor.leak"
    hass.states.async_set(guard, "off", {"device_class": "moisture"})
    handler = AsyncMock()
    hass.services.async_register("switch", "turn_on", handler)

    async def response(method, *args, **kwargs):
        if method == "post":
            hass.states.async_set(guard, "on", {"device_class": "moisture"})
            return {}
        return FULL if hass.states.is_state(guard, "off") else EMPTY

    client._request.side_effect = response
    with pytest.raises(ServiceValidationError) as exc:
        await call(
            hass,
            "clear_all_alerts",
            event_ids=["event"],
            restore_water=True,
            valve_entity_id=valve,
            leak_sensor_ids=[guard],
        )
    assert exc.value.translation_key == "leak"
    handler.assert_not_awaited()


async def test_no_ambiguous_writes(hass, client, entry):
    other = MockConfigEntry(
        domain=DOMAIN,
        data={"location": "other"},
        unique_id="other",
        state=ConfigEntryState.LOADED,
    )
    other.add_to_hass(hass)
    client._request.reset_mock()
    with pytest.raises(ServiceValidationError):
        await call(hass, "clear_all_alerts", event_ids=["event"])
    client._request.assert_not_called()


async def test_admin_required(hass, client, entry, hass_read_only_user):
    from homeassistant.core import Context
    from homeassistant.exceptions import Unauthorized

    user = hass_read_only_user
    client._request.reset_mock()
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            "clear_all_alerts",
            {"event_ids": ["event"]},
            blocking=True,
            context=Context(user_id=user.id),
        )
    client._request.assert_not_called()
