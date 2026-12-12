# Spool printer profiles

The [acceptance matrix](hardware-acceptance.md) maps the implemented software
criteria to #149 and provides existing read-only API queries for later P2S/X1C
telemetry collection. The required real-device validation cannot currently be
performed; #149 remains open, including unconfirmed H2 hotend/rack contexts.

The spool editor's **Printer profiles** tab supports one filament preset override
per printer model, in both local inventory and Spoolman mode. Model keys come
from PrintOps's existing printer-model registry; long model names and documented
internal codes normalize to the same key. Unknown model keys are rejected.

The resolution order is:

1. An override for the target printer's persisted model.
2. The spool's existing general preset, when that model has no override.
3. The material's generic preset when the selected preset cannot be resolved.

Choosing **Generic material preset** writes an explicit empty override. It does
not inherit the general preset or the previous spool's AMS preset. Choosing
**Use general preset** removes the override. Copies and bulk-created spools
receive their configured overrides; ordinary edits preserve untouched mappings.

In the **Filament** tab, choose **Remove** next to **Slicer Preset** while editing
or copying a spool, then save. This clears the general preset's code and name
while retaining configured model overrides and K profiles. Closing the preset
search without choosing an option preserves the saved name even when its preset
is missing from the list.

Im nativen Spulenlager kannst du unter **Filament** die minimale und maximale
Düsentemperatur speichern. Ist ein Bereich im gewählten Preset verfügbar und
sind noch keine Werte hinterlegt, zeigt die Maske einen Vorschlag. Beim
Bearbeiten bleiben unveränderte Werte erhalten. Beim Kopieren werden die
gespeicherten Werte übernommen. Beide Felder können einzeln geleert werden.

In the native spool inventory, set the minimum and maximum nozzle temperature
under **Filament**. The editor suggests the selected preset's range when it is
available and the spool has no stored values. An unrelated edit preserves the
stored range. A copy carries over the stored values. Each field can be cleared
independently.

Im Slice-Dialog kann jeder auf der Platte verwendete Filamentslot unter
**Düsentemperatur** einen Wert für die normalen Schichten erhalten. Erlaubt
sind ganze Grad Celsius von 165 bis 360. Ein leeres Feld verwendet den
Profilwert. Die Temperatur gilt nur für den aktuellen Slice-Auftrag und
wird zusammen mit dem gewählten Profil an den Sidecar gesendet. Die Quelldatei
und das gespeicherte Profil bleiben erhalten. Mit eigener Temperatur verwendet
der Auftrag durchgehend die gewählten Profile. Scheitert der Slice, bleibt
der Fehler sichtbar.

In the Slice dialog, open **Nozzle temperature** on a filament slot used by
the plate. Enter a whole number from 165 to 360 °C for normal layers, or leave
it blank to use the preset. The value applies to the current slice job. The
source file and saved profile are preserved. A job with an explicit
temperature keeps the selected profiles throughout. If slicing fails,
PrintOps shows the error.

If the separate model-map save fails, the editor retains the draft and saved
spool IDs. Retrying saves the profiles without repeating a successful spool
create or update; bulk retries reuse every created ID. The editor reports success
and closes only after the requested profiles are saved.
The assignment paths and slot display use the same model resolver. RFID paths
keep the firmware's tag metadata and use existing calibration selection commands.

Bei einer verzögerten Zuordnung in der internen Spulenverwaltung lädt PrintOps
das Cloud-Preset nur für das ursprüngliche Konto oder den ursprünglichen
API-Schlüssel mit gültiger Cloud- und Druckerfreigabe. Ein geändertes Preset
erfordert eine neue Zuordnung, um diese Freigabe anzuwenden. Bestehende
Zuordnungen ohne gespeicherte Freigabe verwenden die lokale Auflösung.

When an internal inventory assignment is deferred, PrintOps resolves the cloud
preset under the original user or API key with current cloud and printer access.
Assign the spool again to authorize a different preset. Existing assignments
without stored authorization use the local lookup path.

Overrides are application-owned records in `spool_filament_preset` and
`spoolman_filament_preset`. Normal database startup creates these tables on both
SQLite and PostgreSQL, including existing installations. Existing spool columns
and presets remain intact; no backfill guesses which model they belong to.
Spoolman overrides live in PrintOps, alongside its existing K-profile records,
and are not written into Spoolman's filament catalog. Protect the PrintOps
database backup when migrating these records. Inventory read/update permissions
gate the new GET/PUT endpoints. The change does not alter weights, reservations,
commercial variants or print release rules.

Calibration selection keys include printer, diameter, reported extruder and
reported HS/HH flow. Saving a reused index never chooses the first row from a
different diameter or flow. Legacy keys are resolved only when exactly one
compatible entry exists. Missing or ambiguous calibration metadata remains
gated by the shared backend resolver. Local and Spoolman storage both support
independent HS and HH selections for one printer/extruder/diameter, including
when firmware reuses the same calibration index. Replacing or removing one
selection leaves the other context intact. Auto-selection chooses within each
reported flow group, including a separate unknown-flow group.

The old Spoolman four-column UNIQUE is replaced by a portable expression index
on spool, printer, extruder, diameter and the explicitly reported HS/HH prefix.
Unknown nozzle values map to NULL in the index and retain their original stored
value. Existing ambiguous unknown rows remain in the database and the resolver
continues to reject them. API writes reject duplicate normalized contexts before
changing rows. Startup migration runs transactionally and idempotently, preserves
IDs, timestamps, printer/spool foreign keys and CASCADE, and also runs after
restoring old SQLite backups. PostgreSQL removes only the old matching UNIQUE
constraint; SQLite copies the table without it. No legacy material name is
converted into Standard or High Flow. If historical explicit HS/HH selections
collide in the same context, migration fails transactionally and preserves the
source rows for explicit correction. Cross-database restore rejects such a
backup before changing destination tables, so conflict-ignore imports cannot
silently discard a selection. Unknown-flow duplicates remain restorable.
Full database backups preserve these
application-owned records; the separate Git printer-calibration restore retains
its existing behavior and is not expanded here.

Device behavior tests use synthetic MQTT payloads. Migration and cross-database
restore are also exercised against an ephemeral PostgreSQL 18 database. X1C firmware 01.12.00.00 and
P2S firmware 01.03.00.00 have not been validated against real device telemetry
in this change. H2 hotend/rack numbering is deliberately not inferred: unknown
physical hotend contexts remain blocked for automatic K selection. This covers
the model-preset and context-safe software portions of #149; live device
acceptance and H2 hotend mapping remain open.
