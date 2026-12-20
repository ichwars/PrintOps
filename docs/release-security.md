# Release integrity and supply-chain verification

## Automated security maintenance

The local `printops-security-maintenance.timer` runs every Monday at 09:00
Europe/Berlin and catches up after a missed run. A fixed set of GitHub API GET
requests collects open Dependabot alerts, code-scanning alerts, automated
security issues, and CI results for the current `main` commit. The private
report in `.cache/security-maintenance/` contains reference numbers and check
statuses. It excludes text from alerts and issues. An API error fails the run.

The report uses the configured GitHub CLI login. A separately managed `GH_TOKEN`
with read access to these endpoints can provide narrower permissions. Keep
credentials outside the checkout and systemd unit files. Templates are in
`install/security-maintenance/`. Use
`python3 tools/run_security_maintenance.py --check-config` to verify access to
all report inputs without writing a report.

Review scanner results and verify each proposed fix in a Pull Request. The
maintainer approves the exact changes before repository writes or a release.
Follow the [release process](../.github/MAINTAINERS.md#release-process) for a
reviewed patch to shipped software or artifacts.

The Windows PDF renderer retains its pinned version. Its separately bundled
native and Python Brotli decoders receive hash-verified security overlays from
MSYS2 UCRT64 and the official PyPI wheel. CI checks native decoder version and
standalone WOFF2-to-PDF rendering before release.

## Release artifacts

PrintOps releases currently avoid external code-signing providers. Windows
installers are published unsigned so releases do not depend on SignPath, Azure
Artifact Signing, commercial certificates, or protected signing secrets.

The remaining release safeguards are:

- GitHub Actions builds release artifacts from repository source;
- release tags must match the supported `v...` version format;
- the repository tag ruleset restricts creation, updates and deletion of `v*`
  tags to the authorized release maintainer;
- Windows installer assets include `SHA256SUMS.txt` and
  `WINDOWS_INSTALLER_UNSIGNED.txt`;
- Windows installer and container workflows publish GitHub artifact
  attestations where supported;
- container releases publish BuildKit provenance and SBOM metadata;
- release Actions are pinned to immutable commit SHAs.

## Windows installers

The Windows workflow builds the installer on `windows-latest`, renames every
installer executable with an `-unsigned` suffix, writes `SIGNING_STATUS.txt`,
computes SHA-256 checksums, and uploads all files to a draft release for `v*`
tags. The upload action explicitly keeps the release as a draft; publication is
a separate step after every required build, scan and attestation is verified.

The Windows build pins the FFmpeg archive by revision and SHA-256. It checks
both fresh downloads and cached copies before staging FFmpeg and ffprobe.
The workflow verifies MP4 encoding, stream probing and scaled JPEG output
with the staged binaries before compiling the installer.

Users should expect Windows SmartScreen to show an unknown-publisher warning.
Before installing, compare the downloaded installer against `SHA256SUMS.txt`
from the same GitHub release.

## Container images

The container workflow validates the release tag and builds and tests
`linux/amd64` and `linux/arm64` on separate native runners. It publishes each
platform by digest with BuildKit provenance and SBOM metadata, then assembles
and attests the combined image index.

Container and installer publication require the triggering tag to resolve to
the event commit and that commit to belong to `main`. Stable promotion runs the
readiness check from the verified `main` SHA and verifies the event commit
before it promotes the image in the `release` environment.

The weekly GHCR cleanup and the automated container publication share a queue.
Cleanup considers only untagged package versions last changed more than seven
days ago. It checks the complete manifest tree and rechecks package metadata
before deletion. Manifest or API errors stop cleanup. Manual dispatch defaults
to a dry run.

The manual stable, beta and daily-beta publishing scripts use a temporary
bridge-network builder with a digest-pinned BuildKit image. For amd64 and
arm64 builds they rely on the image's bundled emulators, so publication does
not register emulators on the host. Review the BuildKit release and verify its
multi-platform manifest digest when updating the pin. A failed architecture
build stops manifest publication.

The container builds FFmpeg and ffprobe from the official FFmpeg 9.1 source
release. The Dockerfile checks the pinned SHA-256 and verifies the signature
against the published FFmpeg release key fingerprint before extracting the
archive. The build applies Debian's compiler and linker hardening flags. The
shipped image includes the signed corresponding source and license
files in `/usr/local/share/doc/ffmpeg/`. Container CI checks the installed
version and exercises representative camera and timelapse media operations.
When updating FFmpeg, verify the release signature and update the Dockerfile
digest and the container runtime test together. Native installations still use
the system package manager, and the Windows installer has a separate FFmpeg
bundle and verification step.

The container package scan tracks Debian dependencies. Weekly security
maintenance and release verification also check the source-built FFmpeg
version and applicable advisories against the
[FFmpeg security page](https://ffmpeg.org/security.html) and the
[Debian tracker for FFmpeg](https://security-tracker.debian.org/tracker/source-package/ffmpeg).

Image tags are assigned by release type:

- stable tags first publish `<version>`; publication of the verified GitHub
  release promotes `latest` only after the exact commit's CI/security, container
  attestation and Windows builds have succeeded;
- release-candidate tags publish `<version>` and `rc`;
- daily tags publish `<version>` and `daily`.

Verify a container attestation by digest or immutable version tag:

```bash
gh attestation verify oci://ghcr.io/ichwars/printops:1.2.7 --repo ichwars/PrintOps
```

## Optional signed tags for native updates

The native in-app updater can still be configured to require signed annotated
Git tags by setting `PRINTOPS_UPDATE_TRUSTED_SIGNERS_FILE` and
`PRINTOPS_UPDATE_SIGNING_PRINCIPAL` on an installation. This is an operator
choice for update trust, not a requirement for publishing GitHub release
artifacts.

When configured, the allowed-signers file must live outside writable PrintOps
data and contain the trusted release principal plus public key:

```text
release@printops ssh-ed25519 AAAAC3...public-key-material...
```

Without that updater trust configuration, GitHub releases remain installable
through the published assets and checksums.
