# Spec: ha-entity-model — V1

## Objective
Define which PrintOps data is exposed to Home Assistant as which entity, with
topic and payload contract. Goal: feel like the Bambu Lab HA integration (one
printer device with state/progress/temperatures/fans/AMS slots, event
entities, device triggers) — and add what only PrintOps knows: queue state,
energy, maintenance, multi-printer overview. Depends on `SPEC-mqtt-discovery`
for the announcement mechanism.

## Tech Stack
Same as mqtt-discovery: paho-mqtt via `mqtt_relay.py`, device-discovery
entities referencing relay topics; new retained topics added to the relay
only where listed below. No new dependencies.

## Commands
- `./test_backend.sh`; targeted: `venv/bin/python3 -m pytest backend/tests -k "mqtt or ha_" -q`
- `cd frontend && npm run test:run`

## Project Structure

- `backend/app/services/ha_entity_model.py` defines the printer and AMS components.
- `backend/app/services/mqtt_relay.py` supplies printer status and events.
- `backend/tests/unit/services/test_mqtt_discovery.py` verifies the payloads and templates.
- `docs/home-assistant-discovery.md` lists the available entities.

## Entity Set (V1)

Components use stable IDs and a `platform` of `sensor`, `binary_sensor`
or `event`. The retained printer status provides print metrics, temperatures,
fans and AMS telemetry. A retained availability topic reports the printer's
connection and stage. The Online binary sensor depends only on relay
availability. Other components require both relay and printer availability.

Event components read existing print, error and filament-low topics. Their
templates attach an `event_type` to each payload and preserve its attributes.
AMS devices reference their printer with `via_device`. Templates select the
unit and tray by hardware ID to handle sparse and reordered reports.

## Testing Strategy
- Unit: catalog shape, availability configuration, and template rendering with
  sparse AMS and tray IDs.
- Relay tests: announcement, reconnect, and retained removals.
- Manual: HA shows all entities with correct values on a live printer; event
  entities fire on print start/complete.

## Boundaries
- Always: entity names/object_ids stable once shipped (HA entity_ids derive
  from them); keep existing topics unchanged; tests green.
- Ask first: adding new retained relay topics; exposing data that leaves the
  printer scope (API-key printer scopes must be respected for plug energy).
- Never: expose credentials or LAN URLs of other devices in attributes;
  change the status topic payload shape.

## Success Criteria
- Printer and AMS devices show current values. Print, error and filament-low
  events expose their types and original attributes.
- `./test_backend.sh` and frontend `test:run` green.

## Out of Scope (Deferred)
- Camera entity, pause/stop/light/speed control from HA (V2, via REST or HACS).
- HACS custom integration (separate repo, V2).
- Queue, energy, maintenance, filament inventory and archive data in HA.

## Open Questions
1. Smart-plug switch (controllable) in V1 or V2? Proposal: V2 — V1 read-only
   like the Bambu reference.
2. Energy source: only smart-plug HA entities, or also printer-reported power?
   Proposal: both, printer power as additional sensor when available.
