# Home Assistant MQTT discovery

With **Home Assistant discovery** enabled, the MQTT relay tells Home Assistant
how to read what it already publishes. Each printer shows up in Home Assistant
as a device with its sensors and event entities — no YAML, no manual MQTT
sensors. This complements the HACS integration
([ha-printops](https://github.com/xeonixo/ha-printops)), which polls the REST
API instead; the two can be used side by side.

It is read-only: Home Assistant can show the printer's state and react to its
events, but cannot control the printer through discovery.

## Requirements

- The MQTT relay is set up and connected (Settings → Integrations → Smart Home → MQTT Publishing).
- Home Assistant's MQTT integration is connected to the **same broker**.
- MQTT discovery is on in Home Assistant (default: Settings → Devices &
  services → MQTT → Configure).

## Turning it on

1. Settings → Integrations → Smart Home → **MQTT Publishing**.
2. Enable MQTT publishing and connect.
3. Turn on **Home Assistant Discovery**.
4. Leave the **Discovery prefix** at `homeassistant` unless you changed it in
   Home Assistant.

| Setting | Description | Default |
| --- | --- | --- |
| Home Assistant discovery | Publish one device discovery message per printer | Off |
| Discovery prefix | Prefix Home Assistant listens on for discovery | `homeassistant` |

Use a nonempty discovery prefix that differs from the relay topic prefix and
contains no MQTT wildcards. On a shared broker, give PrintOps instances
different relay topic prefixes and avoid registering the same printer serial
under the same discovery prefix.

## What appears in Home Assistant

Each printer becomes a device (manufacturer Bambu Lab, model, serial, firmware;
links to the external URL if set). Entities read the existing retained status
topic `printops/printers/{serial}/status` and are available only while the
relay is online and the printer is connected. The Online sensor remains
available while the relay is online and reports whether the printer is connected.
The retained printer status also carries `door_open`, `active_extruder`,
`tray_now` and `hms_errors` for MQTT subscribers. While a printer is offline,
the first three fields are `null` and the error list is empty.

Sensors: state, stage, progress, remaining time, current print, layer, nozzle /
nozzle target / bed / bed target / chamber temperature, WiFi signal (disabled
by default), cooling/aux/chamber/heatbreak fan (aux and heatbreak disabled by
default).

Binary sensors: online, chamber light.

Event entities: print started / completed / failed, printer error,
filament low (state topics `printops/printers/{serial}/print/...`,
`.../error`, `.../filament/low`).

### AMS units

Each AMS unit appears as its own device, connected through its printer
(named like `X1C AMS 1`). Entities: humidity, temperature, drying time
remaining, and one slot sensor per tray — state is the filament type (e.g.
`PLA`) or `empty`, with `color`, `remaining`, `brand` and `name` as
attributes. AMS units are announced from the printer's status report: a new
unit appears as a device, a removed unit is retracted.

## Lifecycle

- A printer is announced after it connects and sends its first status.
- Devices are re-announced when the broker reconnects and when Home Assistant
  sends its birth message (`homeassistant/status` = `online`); configs are
  retained, so HA also finds them after its own restart.
- Deleting a printer, disabling discovery or MQTT, changing brokers or either
  prefix, and clean shutdown retract affected devices with empty retained config
  messages. If the original broker is unreachable, PrintOps retries the
  removals when it reconnects to that broker during the same process.
- The retained `printops/printers/{serial}/availability` topic carries the
  printer's connection status and current stage while discovery is enabled.
- The relay's retained `printops/status` also reports an unexpected broker
  disconnect through an MQTT last will, whether discovery is enabled or disabled.
  A printer connection change bypasses the update limit on its retained status topic.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| No device appears | Relay shows connected; HA MQTT integration uses the same broker; discovery prefix matches; printer has reported at least one status |
| `mosquitto_sub -t "homeassistant/device/#" -v` shows nothing | Discovery is off, or discovery prefix == topic prefix (rejected at save) |
| Device stays after removal | Clear its retained config on the original broker if PrintOps restarted before it could send the removal |
| All entities unavailable | PrintOps or the printer is offline — see the availability rules above |
