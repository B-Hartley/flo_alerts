# Flo Alerts

Experimental companion to Home Assistant's built-in Moen Flo integration. No additional credentials or YAML configuration.

[Open in Home Assistant Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=B-Hartley&repository=flo_alerts&category=integration)

## Installation

Requires Home Assistant 2026.11 or later. In Settings > Marketplace choose Add from link and enter https://github.com/B-Hartley/flo_alerts. Install, restart if prompted, then go to Settings > Devices & services > Add integration > Flo Alerts. Select your existing Flo location. Keep the original Flo integration installed.

## Actions

Use Developer Tools > Actions: `flo_alerts.get_alerts` retrieves outstanding warning and critical alerts. `flo_alerts.clear_alert` accepts the numeric `alarm_id` from that response. Specify `location_id` if multiple locations are configured. Both actions require administrator access.

Investigate the underlying cause before acknowledging. An alarm type ID is not a unique event ID. Multiple events of the same type may be affected. The action requests zero snooze seconds and verifies remaining alerts; it does not explicitly change the valve or mode. If a write fails, retrieve alerts before retrying.

## Status

Development preview 0.5.0. Live compatibility with the built-in Flo runtime and private aioflo request method is not yet verified. Live retrieval was confirmed by the user on 0.2.0; the dashboard and bulk acknowledgement still require live testing. No account credentials or personal captures are included.

## Development

Run `python -m unittest discover -s tests` and `ruff check .`. See [Home Assistant development guidelines](https://developers.home-assistant.io/docs/development_guidelines/).

## Dashboard

After updating and restarting, check Developer Tools > States for `sensor.flo_active_alerts` (use the actual entity ID if renamed). In Settings > Dashboards > Resources (advanced mode may be needed), add `/flo_alerts/flo-alerts-card.js?v=0.5.0` as a JavaScript module. Create a dashboard and paste the contents of [dashboard.yaml](dashboard.yaml) in its raw configuration editor, or add a manual card with type `custom:flo-alerts-card` and entity `sensor.flo_active_alerts`. The sensor polls every minute. The card requires confirmation and administrator access for acknowledgement; bulk acknowledgement checks the reviewed event IDs against the current alerts. Individual actions acknowledge alarm types, not unique events. No extra frontend plugin is needed.

## Monitoring a location

The location ID selects a location already visible to the built-in Flo integration. Setup reads alerts before saving. Each location has one service device and an active alert count sensor. Its attributes include location_id, critical_count and alerts with event and alarm IDs, severity, device, title, message and creation time. These details can appear in history. Diagnostics only report availability and count.

Use this read-only script to check a single configured location before investigating a warning.

```yaml
sequence:
  - action: flo_alerts.get_alerts
    response_variable: report
  - action: persistent_notification.create
    data:
      message: "Flo has {{ report.count }} outstanding alerts."
```

All four actions are administrator-only. Pass location_id when more than one location is loaded. get_alerts returns location_id, count and alerts. refresh requests a sensor poll. clear_alert optionally checks event_ids for the selected alarm type and returns still_triggered, remaining_count and remaining_alerts with the location and alarm IDs when a response is requested.

clear_all_alerts requires event_ids for the entire reviewed list. Leave restore_water off unless you have physically investigated and resolved the shutoff. Restoration requires a closed Flo switch in valve_entity_id, a matching alarm 83 and a nonempty leak_sensor_ids list of dry binary sensors with the moisture device class. These checks run again for valve state and dryness after acknowledgement. A sensor without the moisture class now blocks restoration. A dry reading cannot guarantee safe plumbing. Acknowledgement and valve control are separate operations. If either fails, inspect the valve and refresh before retrying.

If setup offers no location, load or reauthenticate Flo first. On communication failure the count becomes unavailable and polling retries every minute. Check Flo connectivity and account access. If the event list changed, review the new list. There are no companion credentials or options. To change locations, remove the old entry and add the new one.

## Removal

Delete the Flo Alerts entry under Settings > Devices & services. Remove dashboard cards, resource and automations, then uninstall the companion and restart. This leaves built-in Flo and provider alerts intact.

## Integration quality

The [Platinum self-assessment](custom_components/flo_alerts/quality_scale.yaml) lists the applicable Home Assistant rules and exemptions. This custom integration has no official Home Assistant tier. Run the full offline verification on Python 3.14 in a clean virtual environment.

```sh
python -m pip install -r requirements-test.txt
python -m mypy
python -m pytest --cov --cov-report=term-missing --cov-report=json:coverage.json
python scripts/check_coverage.py
```

The coverage check requires over 95% per module including branches, and 100% for the configuration flow and diagnostics.
