# Slicer-API sidecar (optional)

Self-contained Docker Compose stack that runs HTTP wrappers around the
OrcaSlicer and/or Bambu Studio CLI. PrintOps's **Slice** action calls
these to slice models server-side, no desktop slicer required.

After a successful slice, **Add to queue** opens the normal print dialog
for the result file. The dialog lets you choose the printer or model and
review print settings before you confirm. Closing it retains the file.

This folder is **optional**. PrintOps works without it — Slice falls back
to opening the model in the user's local desktop slicer via URI scheme.
Enable the API path by:

1. Starting one or both services here
2. **Settings → Slicer → Use Slicer API** = on
3. Set **Slicer sidecar URL** for whichever slicer you've started

## Quick start

```bash
cd slicer-api/
cp .env.example .env       # edit ports if you like

# OrcaSlicer only (default profile):
docker compose up -d
curl http://localhost:3003/health

# Both slicers:
docker compose --profile bambu up -d
curl http://localhost:3001/health   # bambu-studio-api
curl http://localhost:3003/health   # orca-slicer-api
```

The default stack pulls the existing third-party GHCR images. Their tags and
platform availability are controlled by the image maintainer, independently of
PrintOps releases. Keep the existing AMD64 route if you already use it.

## Native OrcaSlicer on ARM64 or AMD64 Linux

An explicit local-build override packages **official OrcaSlicer 2.5.3** for
`linux/arm64` or `linux/amd64`, with the existing profile-resolving HTTP wrapper.
**Existing installation:** migrate saved profiles/bundles using the
[data-switch instructions below](#data-persistence-and-switching-an-existing-installation)
before your first native start; this option uses a separate named volume.

```bash
cd slicer-api/
cp .env.example .env  # first setup only; preserve an existing .env
# Run on the target architecture; Docker selects its native platform.
docker compose -f docker-compose.yml -f compose.native.yml up -d --build
curl --fail http://localhost:3003/health
```

This builds a local `printops-orca-native:2.5.3` image; nothing is published or
pulled under that name. BuildKit/Docker Compose v2, a 64-bit Linux host, internet
access to GitHub, npm and the OS repositories, and space for build layers are
required. The Ubuntu 24.04 userspace is inside the container. Build/slice memory
and duration depend on the model; **2 GB operation has not been measured**.
A Raspberry Pi requires a 64-bit OS. Docker Desktop on Apple Silicon runs this
inside its Linux VM; this is not a macOS-native executable. ARMv7/32-bit is not
supported. The new option only changes Orca; it adds no Bambu Studio ARM64 build.

Do not set `DOCKER_DEFAULT_PLATFORM=linux/amd64` on an ARM64 host. Cross-building
with QEMU is not evidence of native slicing. The dedicated
[CI workflow](../.github/workflows/slicer-native.yml) uses `ubuntu-24.04-arm` and
`ubuntu-24.04` without QEMU: it checks host, image and ELF architecture, engine
version, bundled/inherited profiles, real multipart slices to G-code and 3MF,
renamed printer profiles, positive metadata headers and invalid-input errors.
Download its `native-orca-*` artifacts for output files and logs. Only a passed
run on the reviewed commit establishes that native runtime check.

### Data persistence and switching an existing installation

The native image runs the wrapper and engine as UID/GID **10001:10001**, with
writable home `/home/orca` (including engine logs) and data directory `/app/data`.
Program files remain root-owned and read-only to that user. The native Compose
override replaces the default `./data/orca` bind mount with the project-scoped
`orca-native-data` named volume. Docker initializes a fresh volume with the
image's ownership; you do not need to change host-directory permissions.

For a new installation, the quick-start command creates the empty volume.
For an existing prebuilt installation, `/app/data` contains saved printer,
process and filament profiles plus imported bundles. **Migrate before switching**
if you need those saved entries. The original `data/orca` directory stays intact;
it is not automatically imported, and a fresh native volume starts empty.
Keep the same Compose project name and directory for migration and later starts.
From `slicer-api/`, after backing up your existing data:

```bash
# Stop the existing writer before taking a consistent copy.
docker compose stop orca-slicer-api
docker compose -f docker-compose.yml -f compose.native.yml build
# This one-off copy runs as root; the service itself always defaults to 10001.
# The old host data is mounted read-only. Refuse to overwrite a non-empty target.
docker compose -f docker-compose.yml -f compose.native.yml run \
  --rm --no-deps --pull never -T --user 0:0 --entrypoint sh \
  -v "$PWD/data/orca:/migration:ro" orca-slicer-api -ec '
    test -z "$(find /app/data -mindepth 1 -print -quit)" || {
      echo "Native data volume is not empty; stop and reconcile it first." >&2
      exit 1
    }
    cp -a /migration/. /app/data/
    chown -R 10001:10001 /app/data
  '
docker compose -f docker-compose.yml -f compose.native.yml up -d
```

If the copy fails, keep the original directory and backup; the non-empty target
check prevents silently overwriting a partial copy on retry. Inspect/reconcile
that target before repeating the migration. Container recreation preserves the
named volume. Do not use `down --volumes` on your real installation unless you
intend to delete that native data.

Rollback to the prebuilt service uses `docker compose up -d orca-slicer-api`
without the native override. It reads the original host directory. Changes made
while using the native service remain in its named volume and are not copied
back automatically; export/back them up before a rollback that must retain them.
The Bambu service continues using its existing bind mount unchanged.

The optional sidecar is an unauthenticated HTTP service. Expose it only to the
PrintOps backend on a trusted network; avoid forwarding its port to the public
internet. When PrintOps itself runs in a container, `localhost` refers to that
container: configure a reachable sidecar host/address in Settings → Slicer.

## Ports

| Service | Default host port | Why this port |
|---|---|---|
| `orca-slicer-api` | **3003** | PrintOps's virtual-printer feature reserves 3000 and 3002 |
| `bambu-studio-api` | **3001** | First free port in that range |

Override via `ORCA_API_PORT` / `BAMBU_API_PORT` in `.env`.

Set `SIDECAR_BIND` in the same `.env` to publish both ports on one host address.
Use `127.0.0.1` for PrintOps running on the same host with host networking, or the
host address that the PrintOps container or proxy uses to reach the sidecar.
Use brackets for IPv6, for example `SIDECAR_BIND=[::1]`. Leaving the value empty
uses the loopback address `127.0.0.1`.

## PrintOps wiring

In the PrintOps UI: **Settings → Slicer**:

- **Preferred Slicer**: pick OrcaSlicer or Bambu Studio.
- **Use Slicer API**: turn on.
- **Sidecar URL**: paste the full URL of the chosen slicer's sidecar.
  Default values match the Compose defaults:
  - OrcaSlicer: `http://localhost:3003`
  - Bambu Studio: `http://localhost:3001`

Leaving the URL field blank uses the `SLICER_API_URL` /
`BAMBU_STUDIO_API_URL` environment defaults from PrintOps's config.

## Planned filament map for dual-nozzle printers

For a dual-nozzle printer PrintOps sends the optional `filamentMap` form field
with one 1-based extruder id per filament profile, comma-separated. It is
planned per slice from printer telemetry: the side the spool is loaded on for a
nozzle rack (H2C, #4074), the side whose nozzle has the profile's size for every
other dual-nozzle model (#729). Reading the live spools and nozzles requires
`printers:read` in addition to the slice permissions; without it PrintOps does
not query printer telemetry and sends no map.

The sidecar must forward the field to the CLI as `--filament-map` together with
`--filament-map-mode Manual`; a value written only into a profile or 3MF is
insufficient, because the CLI reads `filament_map` from its own flag alone.
Both the pinned native wrapper (commit `631215737a02364eaef35172d80bfd2b548d1d1e`
and later) and the pinned default images accept the field; an older sidecar
ignores it and slices from its own default, so check the configured sidecar
version rather than assuming. Without the field, or when loading and
nozzle sizes are ambiguous, PrintOps leaves the slicer's grouping unchanged,
and a plate the user mapped by hand in Bambu Studio keeps that map.

Slice-side selection does not release PrintOps's physical H2C
`nozzle_mapping` dispatch, which remains subject to the hardware acceptance in
`docs/h2c-nozzle-mapping-dispatch-audit.md`.

## Nozzle flow per extruder / Düsendurchfluss pro Extruder

For a printer with High Flow or E3D High Flow nozzles the Slice dialog sends
the optional `nozzleVolumeType` form field, one value per slicer extruder:
`Standard`, `High Flow` or `E3D High Flow`, comma-separated. Left out, the
backend reads the flow from the first connected printer of the profile's model
whose nozzles report a flow at the profile's size (the target printer when one
is named) and slices for Standard when none does. A dual-nozzle or nozzle-rack
printer, a nozzle that reports its material instead of a flow (X1 / P1), and
unknown telemetry keep the slicer default instead of guessing.

The sidecar must forward the field to the CLI as `--nozzle-volume-type`; a
value written only into a profile or 3MF is insufficient. PrintOps checks the
resulting 3MF's `nozzle_volume_type` against the selected flow and refuses the
file when it does not match, so a sidecar too old for the field cannot hand the
printer a file that triggers the nozzle-mismatch warning (HMS 0500-803C).

A hotend rack sends no `nozzleVolumeType` at all. An H2C's six and an H3C's nine
hotends each print with their own flow, which the sidecar reads from the rack
(`--extruder-nozzle-volume-type`, #709) and prefers over one per-extruder list;
sending a list would override the rack, so PrintOps keeps the field empty for
these models, complete rack or not.

The queue dispatch reads the flow a file was sliced for from its 3MF (or the
library row's metadata) and passes over a printer whose fitted nozzle proves
another flow — for single-extruder files only. A dual-extruder file states one
flow per side, and which side a plate prints from is not settled at queue time,
so those files keep the size-only check. A job pinned to a printer waits for the
nozzle it needs rather than starting a print the printer refuses.

## H2S High Flow als lokales Profil / H2S High Flow as a local profile

Der native OrcaSlicer-2.5.3-Sidecar kann High Flow für das mitgelieferte
H2S-Maschinenprofil mit 0,4-mm-Düse aus einem lokalen Profil übernehmen.
Importiere diese JSON-Datei unter **Profile → Lokal** und wähle anschließend
**H2S 0.4 High Flow** als Druckerprofil im Slice-Dialog.

The native OrcaSlicer 2.5.3 sidecar can select High Flow for the bundled H2S
0.4 mm machine through a local profile. Import this JSON in **Profiles → Local**
and choose **H2S 0.4 High Flow** as the printer profile in the Slice dialog.

```json
{
  "type": "machine",
  "name": "H2S 0.4 High Flow",
  "from": "User",
  "inherits": "Bambu Lab H2S 0.4 nozzle",
  "printer_model": "Bambu Lab H2S",
  "nozzle_volume_type": ["High Flow"]
}
```

Für Standard wähle das mitgelieferte **Bambu Lab H2S 0.4 nozzle**. Bei einem
lokalen Orca-Profil mit explizitem High Flow muss das Ergebnis-3MF die
Variante bestätigen. Bei fehlender Bestätigung oder einem Slicerfehler zeigt
PrintOps einen Fehler an. Geprüft wurde die native H2S-0,4-mm-Ausgabe mit
einem synthetischen Modell. Bambu Studio, weitere Modelle, eingebaute Düsen
und die Druckfreigabe erfordern eine eigene Abnahme.

For Standard, choose the bundled **Bambu Lab H2S 0.4 nozzle**. With an explicit
High Flow selection in a local Orca profile, the output 3MF must confirm the
variant. PrintOps reports an error if confirmation is missing or slicing fails.
The native H2S 0.4 mm export was verified with a synthetic model. Bambu Studio,
other models, installed nozzles, and print dispatch need separate verification.

## Sources and integrity

The default services pin an image digest for `ghcr.io/maziggy/orca-slicer-api` and
`ghcr.io/maziggy/bambu-studio-api`. `SIDECAR_TAG` explicitly selects an existing tag instead;
PrintOps does not publish those repositories or guarantee `printops-X.Y.Z` tags.

Both default digests are the upstream `daily` build of 2026-12-29, resolved
2026-12-30:

| Service | Pinned reference |
|---|---|
| `orca-slicer-api` | `daily@sha256:6715f80d1c4523eeb37dafedc9a4975d52ba228106b05bd3981ca00b0f43bee9` |
| `bambu-studio-api` | `daily@sha256:0bda019cdb3efc4a60fc6a11c656641d1c291a1ac9e9d066619bc0926da4334a` |

That build is the first published one whose `/slice` route parses
`nozzleVolumeType` (`Standard`, `High Flow`, `E3D High Flow`) and the hotend
rack; every released version tag still predates it (`bambuddy-1.4.1` is the
manifest of 2026-12-23, identical to the old `latest` pin, without the field).
Verified
before pinning: both manifests resolve from the registry, both configs report
`created` 2026-12-29 (08:21Z and 08:26Z), and the wrapper layer of each image
contains `nozzleVolumeType`, `E3D High Flow` and `--extruder-nozzle-volume-type`
in `/app/dist/routes/slicing/slicing.service.js`. An image from before that
commit slices every extruder for a Standard nozzle, and a High Flow printer then
warns at the start of the print (HMS 0500-803C). To re-pin, resolve the new
digest (anonymous GHCR token, then `HEAD` the tag's manifest for
`docker-content-digest`) and repeat those checks.

The local native image pins the
[`maziggy/orca-slicer-api`](https://github.com/maziggy/orca-slicer-api/tree/631215737a02364eaef35172d80bfd2b548d1d1e)
wrapper at `631215737a02364eaef35172d80bfd2b548d1d1e` ("feat(slicing):
E3D High Flow nozzle volume type"). Its archive SHA256 is
`c97d4048ed5ec233a309e5dc2a33f2625bf66398156f2f742f1d0f34a5535ea6`.
That commit is the first one whose `/slice` route parses `filamentMap` and
forwards it as `--filament-map` with `--filament-map-mode Manual`, and parses
`nozzleVolumeType` per extruder and forwards it as `--nozzle-volume-type`
(`Standard`, `High Flow` or `E3D High Flow`); an earlier pin predates both and
would drop the planned map and the selected flow. The overlayed
`package.json` / `package-lock.json` are unchanged between the two commits, so
the manifest hashes below still apply.
The fork preserves inherited profile flattening, user/clone normalization,
sentinel removal, companion templates, library profiles, renamed printer
compatibility and existing upload limits. Its locked npm dependencies are
installed with `npm ci --ignore-scripts`, compiled and pruned for production.
A reviewed manifest/lock overlay updates affected dependencies while keeping
the pinned application source and engine unchanged:

| File | SHA256 |
|---|---|
| `package.json` | `65be8c51edc05dfcdfcbb21c2fd091f8655a53b308c873d7b658324302748d06` |
| `package-lock.json` | `d08d30b4a1be4863fb04026154a5b753d7829e199bcfe81a53396b8055e87054` |

The development overlay uses exact `fix-esm-import-path` 1.10.3 in place of
`tsc-esm-fix` and its unpatched glob/parser dependency chain. Vitest 4.1.12
fixes the manual mock registration and Windows redirect traversal advisories;
the explicit Vite 7 dependency retains the existing test toolchain. The build
compiles the upstream TypeScript and fixes its relative ESM imports. ESLint
resolves cross-spawn 7.1.2 in both the frontend and native wrapper.
Production dependencies use unzipper 0.12.5 for opening profile bundles and
3MF archives, and glob 15.0.21 for profile ZIP creation, as well as
Multer 2.5.0, body-parser 2.4.0 and qs 6.17.1,
including their required decoder updates. They retain the previous fixes in
brace-expansion 2.1.7, lodash 4.18.1, path-to-regexp 8.4.2 and proxy-addr 2.0.8.
Build-time dependency regressions exercise compressed HTTP bodies, late multipart
callbacks and hostile comma serialization before and after production pruning.
These fixes apply to this local native build; separately maintained third-party
images require their own updates.

When the dependency build layer executes, it runs a full `npm audit` before
compilation, the existing wrapper unit tests, and `npm audit --omit=dev` after
pruning. Any reported vulnerability or audit-service failure fails that build.
Docker may reuse a previously successful cached layer, including its old audit result. Use
`docker compose -f docker-compose.yml -f compose.native.yml build --no-cache --pull`
when you need a fresh advisory check; `--pull` alone does not invalidate that
layer. The npm audits do not cover OS packages or the independently maintained
prebuilt images used by the default services. For dependency updates, extract
the pinned wrapper and apply both tracked metadata overlays before running
`npm audit fix --package-lock-only --ignore-scripts`. Review the complete diff,
verify a clean install, build, unit tests and native HTTP smoke on both
architectures, then update both metadata files and their Dockerfile checksums.
For a wrapper-source update, also reconcile the overlay with its new manifest.
Do not refresh dependencies silently during a build.

The image includes the AGPL license and corresponding wrapper source under
`/app/wrapper-source`; the linked pinned repository contains the complete source.

Official assets from the
[OrcaSlicer 2.5.3 release](https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/v2.5.3):

| Platform | Ubuntu2404 AppImage | SHA256 |
|---|---|---|
| ARM64 | `OrcaSlicer_Linux_AppImage_Ubuntu2404_aarch64_V2.5.3.AppImage` | `c81ccb6553e92d138d3a67e887029cf82f7f68c44df7a6c9fea9eb0675f53810` |
| AMD64 | `OrcaSlicer_Linux_AppImage_Ubuntu2404_V2.5.3.AppImage` | `9f267beb0d6264d0326c888616d2a5a81461acb847de1c44a5a3178b3049b89a` |

`native_build.py` verifies each archive before extraction and verifies both the
AppImage runtime and extracted engine's 64-bit little-endian ELF machine.
Unsupported or mismatching architectures fail the build. Native extraction
needs no FUSE device. Docker base indexes are digest-pinned; OS packages still
come from their signed live repositories, so rebuilds are not byte-identical.

## Updating and fallback

For the existing prebuilt route:

```bash
docker compose pull
docker compose --profile bambu up -d
```

For the native route, update the reviewed source/asset pins in `native_build.py`
and the base digests in `Dockerfile`, verify primary release metadata, and run
both native CI architectures before adopting a new engine. Rebuild explicitly:

```bash
docker compose -f docker-compose.yml -f compose.native.yml build --pull
docker compose -f docker-compose.yml -f compose.native.yml up -d
```

`SIDECAR_TAG` does not alter the native engine or wrapper. To return to the
existing prebuilt Orca service on a compatible AMD64 host, run the default
Compose commands without the override. On an unsupported host, run the sidecar
on a separate supported Linux machine and configure its reachable URL. Disabling
**Use Slicer API** restores PrintOps's local desktop-slicer URI flow.

Local integrity tests and the disposable-container HTTP smoke:

```bash
python3 -m unittest discover -s slicer-api/tests -v  # from repository root
# With printops-orca-native:2.5.3 built, verify non-root, migration, persistence,
# and all ten real HTTP tests in a unique disposable Compose project:
SIDECAR_SMOKE_PORT=13038 bash slicer-api/tests/nonroot_native.sh
# Or test HTTP only against an already running disposable sidecar:
SIDECAR_URL=http://127.0.0.1:3003 python3 slicer-api/tests/smoke_native.py
```

The smoke test only accepts a loopback URL and does not contact a printer.

## Troubleshooting

- **`address already in use` on port 3000 or 3002** — PrintOps's
  virtual-printer feature owns those. Don't change `ORCA_API_PORT` to
  3000 or 3002.
- **`/health` reports `version: "unknown"`** — the wrapper could not parse
  the version. Check `checks.orcaslicer.available` and run `AppRun --help`;
  the native Orca build must report 2.5.3. BambuStudio may use a different
  help-output format.
- **Slice returns "Failed to slice the model"** — inspect the response
  `details` and container logs. For a retained input/profile triplet, re-run
  inside the container:

  ```bash
  docker exec orca-slicer-api /app/squashfs-root/AppRun --slice 1 \
      --load-settings "/path/to/printer.json;/path/to/preset.json" \
      --load-filaments /path/to/filament.json \
      --allow-newer-file --outputdir /tmp/out /path/to/model.3mf
  ```
