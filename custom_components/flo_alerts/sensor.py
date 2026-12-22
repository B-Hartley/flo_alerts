"""Outstanding alerts for a single location."""

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import CONF_LOCATION
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import Coordinator, FloEntry
from .const import DOMAIN

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant, entry: FloEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([AlertsSensor(entry.runtime_data, entry.data[CONF_LOCATION])])


class AlertsSensor(CoordinatorEntity[Coordinator], SensorEntity):
    """Count outstanding alerts and expose their details."""

    _attr_has_entity_name = True
    _attr_translation_key = "active_alerts"
    _attr_native_unit_of_measurement = None

    def __init__(self, coordinator: Coordinator, location: str) -> None:
        """Initialize sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{location}_active_alerts"
        self._location = location
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, location)},
            name="Flo",
            manufacturer="Moen",
            model="Flo location",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> int:
        """Return outstanding count."""
        return len(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return normalized alerts."""
        return {
            "location_id": self._location,
            "alerts": self.coordinator.data,
            "critical_count": sum(
                a["severity"] == "critical" for a in self.coordinator.data
            ),
        }
