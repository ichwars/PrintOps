# H2C nozzle-mapping dispatch audit

Status: software safety boundary implemented; hardware release pending.

The [acceptance matrix](hardware-acceptance.md) distinguishes the completed
software boundary from the mandatory real-device evidence in #126 and #150,
and describes private collection and anonymization. Neither O1C nor O1C2
hardware is available for this acceptance; both release paths remain blocked.

## Data flow and owner

The Virtual Printer receives Bambu Studio's `project_file` MQTT payload and
stores its opaque `nozzle_mapping` on the queue item. The scheduler transports
that value unchanged. The canonical safety owner is the MQTT command builder
in `backend/app/services/bambu_mqtt.py`, because that is the last point before
physical IDs reach a printer.

Printer records now keep three facts separately:

- `model`: the human-readable display model, for example `H2C`;
- `model_code`: the raw/internal code, currently `O1C` or `O1C2` for H2C;
- `firmware_version`: the last version reported by MQTT `get_version`.

An H2C cannot be newly registered without selecting its raw model code.
Discovery preserves the raw code instead of discarding it during display-name
normalization.

## Safe mapping boundary

Only flat physical arrays with 8 or 32 entries are structurally eligible.
Accepted entries are `-1`, fixed-carriage ID `1`, and rack IDs `16` through
`21`. Compact logical indices, nested/multi-group values, unknown physical
IDs, empty arrays, invalid JSON, and all other lengths are rejected.

Structural validity does not enable dispatch. The capability table
`H2C_NOZZLE_MAPPING_MIN_FIRMWARE` is intentionally empty. Consequently no
H2C/O1C/O1C2 physical mapping is emitted, and H2D, H2D Pro, X2D, and other
models never inherit the H2C field. The fallback is logged with display model,
raw code, firmware and a machine-readable reason; the print command itself is
still sent without `nozzle_mapping`.

## Single-filament slice side (#4074, #729)

The slice planner holds one filament map for a slice, derived by one planner in
`backend/app/services/filament_map.py`. Two reasons lead to it, and only one
applies per printer model:

- A nozzle rack (H2C, O1C, O1C2) does not have "the job's" nozzle fitted, so
  the side comes from the live spool report: for a plate that prints exactly one
  filament, the extruder the matching spool is loaded in.
- Every other dual-nozzle model (H2D, X2D) has two fitted nozzles; when only one
  side carries the profile's nozzle size, every filament is placed on it.

The map requires `printers:read` in addition to the slice permissions. Without
it the planner is not called at all, so no printer row or status is read. The
`RowVisibility` printer scope already intersects the user's grants with an API
key's printer ids, and a named target printer narrows the lookup to that one
printer (pipeline target, or the source archive's printer on a re-slice).

Ambiguous loading, a plate or file the user mapped by hand in Bambu Studio,
several filaments on the plate, offline printers and telemetry failures keep the
previous slicer default. A slice of all plates is never narrowed to one plate's
used slot: a Manual map on any plate stops the planned map, so no single map
overwrites a per-plate manual assignment.

When a map was planned, the embedded-settings fallback is refused instead of
retried: that retry sends no printer profiles, so the map cannot be carried and
the slicer would choose the side (and the nozzle) again. One rule covers both
reasons.

The sidecar must accept `filamentMap` and forward it as `--filament-map` with
`--filament-map-mode Manual`. The native wrapper pin in
`slicer-api/native_build.py` was updated to commit `6ba12014216e39325e2f87fe51d728fa798d9118`,
the first wrapper whose `/slice` route parses the field;
`slicer-api/tests/test_native_build.py` keeps pin, archive hash, README and the
wire format in agreement. A configured prebuilt sidecar image may still be
older and ignore the field.

This read-only planning does not change printer, queue, order, inventory, or
physical dispatch behavior, and it is not a hardware release. The empty
`H2C_NOZZLE_MAPPING_MIN_FIRMWARE` table and every requirement below stay
unchanged. An end-to-end fixed/rack print still needs both a compatible
sidecar and the physical dispatch evidence required by #126/#150.

## Hardware release checklist

Before adding any entry to the capability table, record all of the following
for the exact raw model code:

1. device-reported raw model code and display model;
2. exact firmware version and the proposed minimum firmware boundary;
3. anonymized native Bambu Studio `project_file` payloads for a fixed-nozzle,
   rack-only, and mixed plate;
4. the corresponding PrintOps payloads after queue intake and immediately
   before MQTT publish;
5. successful A/B prints for all three cases, including cleaning, ABL,
   carriage selection, first layer and final part placement;
6. regression results showing no changed mapping behavior for H2D, H2D Pro,
   X2D, single-nozzle models, delayed Virtual Printer MQTT, or retry paths.

The upstream H2C test at firmware `01.02.00.00` is useful evidence but is not a
PrintOps minimum-firmware claim: its raw device code was not recorded and the
local PrintOps installation has no H2C hardware. Until the checklist is
completed, the empty capability table is the required production state.
