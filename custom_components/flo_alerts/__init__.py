"""Flo Alerts companion integration."""

import asyncio
import logging
from datetime import timedelta
from pathlib import Path
from typing import Any

import probatio as vol
from homeassistant.components.flo.coordinator import FloDeviceDataUpdateCoordinator
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_LOCATION, Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import (
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import service
from homeassistant.helpers.typing import ConfigType
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import Alerts, ChangedAlerts, Client, acknowledge, active_alerts
from .const import DOMAIN

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


Devices = list[FloDeviceDataUpdateCoordinator]
Coordinator = DataUpdateCoordinator[Alerts]
FloEntry = ConfigEntry[Coordinator]
Locations = dict[str, tuple[Client, Devices]]


def locations(hass: HomeAssistant) -> Locations:
    """Discover loaded Flo locations."""
    found: Locations = {}
    for entry in hass.config_entries.async_entries("flo"):
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None or entry.state is not ConfigEntryState.LOADED:
            continue
        for device in runtime.devices:
            found.setdefault(device.location_id, (runtime.client, []))[1].append(device)
    return found


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register integration actions."""
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                "/flo_alerts/flo-alerts-card.js",
                str(Path(__file__).parent / "www" / "flo-alerts-card.js"),
                False,
            ),
        ]
    )
    lock = asyncio.Lock()

    def resolve(call: ServiceCall) -> tuple[str, Client, Devices]:
        configured = {
            entry.data[CONF_LOCATION]
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
        }
        found = {
            key: value for key, value in locations(hass).items() if key in configured
        }
        location = call.data.get("location_id")
        if location is None and len(configured) == 1 and len(found) == 1:
            location = next(iter(found))
        if location not in found:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="location"
            )
        return location, *found[location]

    async def get_alerts(call: ServiceCall) -> dict[str, Any]:
        """Return outstanding alerts."""
        location, client, _ = resolve(call)
        try:
            async with lock, asyncio.timeout(45):
                alerts = await active_alerts(client, location)
        except Exception as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="fetch"
            ) from err
        return {"location_id": location, "count": len(alerts), "alerts": alerts}

    async def clear_alert(call: ServiceCall) -> dict[str, Any]:
        """Acknowledge one alarm type and verify the result."""
        location, client, devices = resolve(call)
        alarm_id = call.data["alarm_id"]
        try:
            async with lock, asyncio.timeout(45):
                expected = (
                    set(call.data["event_ids"]) if "event_ids" in call.data else None
                )
                remaining = await acknowledge(client, location, alarm_id, expected)
        except ChangedAlerts as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="changed"
            ) from err
        except Exception as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="ack"
            ) from err
        await asyncio.gather(
            *(device.async_request_refresh() for device in devices),
            return_exceptions=True,
        )
        await refresh_location(location)
        return {
            "location_id": location,
            "alarm_id": alarm_id,
            "still_triggered": any(a["alarm_id"] == alarm_id for a in remaining),
            "remaining_count": len(remaining),
            "remaining_alerts": remaining,
        }

    async def refresh_location(location: str) -> bool:
        for entry in hass.config_entries.async_entries(DOMAIN):
            if (
                entry.data[CONF_LOCATION] == location
                and entry.state is ConfigEntryState.LOADED
            ):
                coordinator: Coordinator = entry.runtime_data
                await coordinator.async_request_refresh()
                return coordinator.last_update_success
        return False

    async def refresh(call: ServiceCall) -> None:
        location, _, _ = resolve(call)
        if not await refresh_location(location):
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="fetch")

    async def clear_all(call: ServiceCall) -> None:
        location, client, devices = resolve(call)
        restore = call.data.get("restore_water", False)
        valve = call.data.get("valve_entity_id", "")
        guards = call.data.get("leak_sensor_ids", [])

        def check_restore() -> None:
            if not valve or not guards:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="guards"
                )
            if any(
                not sensor.startswith("binary_sensor.")
                or not hass.states.is_state(sensor, "off")
                or (state := hass.states.get(sensor)) is None
                or state.attributes.get("device_class") != "moisture"
                for sensor in guards
            ):
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="leak"
                )
            if not valve.startswith("switch.") or not hass.states.is_state(
                valve, "off"
            ):
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="closed"
                )

        try:
            async with lock, asyncio.timeout(45):
                before = await active_alerts(client, location)
                expected = set(call.data["event_ids"])
                if expected != {a["event_id"] for a in before}:
                    raise ServiceValidationError(
                        translation_domain=DOMAIN, translation_key="changed"
                    )
                if restore:
                    check_restore()
                    registry = er.async_get(hass)
                    valve_entry = registry.async_get(valve)
                    matching = [
                        device
                        for device in devices
                        if valve_entry is not None
                        and valve_entry.platform == "flo"
                        and valve_entry.unique_id
                        == f"{device.mac_address}_shutoff_valve"
                    ]
                    if len(matching) != 1 or not any(
                        a["alarm_id"] == 83 and a["device_id"] == matching[0].id
                        for a in before
                    ):
                        raise ServiceValidationError(
                            translation_domain=DOMAIN, translation_key="match"
                        )
                if before:
                    from .api import BASE

                    await client._request(
                        "post",
                        BASE + "/action",
                        json={
                            "locationId": location,
                            "alarmIds": sorted({a["alarm_id"] for a in before}),
                            "snoozeSeconds": 0,
                        },
                    )
                remaining = await active_alerts(client, location)
                if restore and not remaining:
                    check_restore()
                    await hass.services.async_call(
                        "switch",
                        "turn_on",
                        {"entity_id": valve},
                        blocking=True,
                        context=call.context,
                    )
        except ServiceValidationError:
            await refresh_location(location)
            raise
        except Exception as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="verify"
            ) from err
        await asyncio.gather(
            *(device.async_request_refresh() for device in devices),
            return_exceptions=True,
        )
        await refresh_location(location)
        if remaining:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="remaining"
            )

    base: dict[object, object] = {vol.Optional("location_id"): cv.string}
    service.async_register_admin_service(
        hass,
        DOMAIN,
        "get_alerts",
        get_alerts,
        schema=vol.Schema(base),
        supports_response=SupportsResponse.ONLY,
    )
    service.async_register_admin_service(
        hass,
        DOMAIN,
        "clear_alert",
        clear_alert,
        schema=vol.Schema(
            {
                **base,
                vol.Required("alarm_id"): vol.All(int, vol.Range(min=1)),
                vol.Optional("event_ids"): [cv.string],
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    service.async_register_admin_service(
        hass,
        DOMAIN,
        "refresh",
        refresh,
        schema=vol.Schema(base),
    )
    service.async_register_admin_service(
        hass,
        DOMAIN,
        "clear_all_alerts",
        clear_all,
        schema=vol.Schema(
            {
                **base,
                vol.Required("event_ids"): [cv.string],
                vol.Optional("restore_water", default=False): cv.boolean,
                vol.Optional("valve_entity_id"): cv.entity_id,
                vol.Optional("leak_sensor_ids"): [cv.entity_id],
            }
        ),
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: FloEntry) -> bool:
    """Validate the selected location."""
    if entry.data[CONF_LOCATION] not in locations(hass):
        raise ConfigEntryNotReady(translation_domain=DOMAIN, translation_key="location")
    location = entry.data[CONF_LOCATION]

    async def update() -> Alerts:
        try:
            async with asyncio.timeout(45):
                return await active_alerts(locations(hass)[location][0], location)
        except Exception as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="fetch"
            ) from err

    coordinator = Coordinator(
        hass,
        logging.getLogger(__name__),
        name="Flo alerts",
        config_entry=entry,
        update_method=update,
        update_interval=timedelta(seconds=60),
    )
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, [Platform.SENSOR])
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FloEntry) -> bool:
    """Unload the location."""
    return await hass.config_entries.async_unload_platforms(entry, [Platform.SENSOR])
