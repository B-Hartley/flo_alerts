"""Expose only availability and aggregate counts."""

from homeassistant.core import HomeAssistant

from . import FloEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: FloEntry
) -> dict[str, object]:
    coordinator = entry.runtime_data
    return {
        "available": coordinator.last_update_success,
        "alert_count": len(coordinator.data),
    }
