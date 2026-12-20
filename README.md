<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/printops-readme-logo-dark.svg">
    <img src="docs/images/printops-readme-logo-light.svg" alt="PrintOps logo" width="360">
  </picture>
</p>

<h1 align="center">PrintOps</h1>

<p align="center">
  <strong>From printer control to complete 3D-print operations.</strong><br>
  A local, self-hosted platform for hobbyists, print farms, small businesses, and developers.
</p>

<p align="center">
  <a href="https://github.com/ichwars/PrintOps/releases"><img src="https://img.shields.io/github/v/release/ichwars/PrintOps?style=flat-square&color=00ae42" alt="Latest release"></a>
  <a href="https://github.com/ichwars/PrintOps/actions/workflows/ci.yml"><img src="https://github.com/ichwars/PrintOps/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <a href="https://github.com/ichwars/PrintOps/actions/workflows/codeql.yml"><img src="https://github.com/ichwars/PrintOps/actions/workflows/codeql.yml/badge.svg?branch=main" alt="CodeQL status"></a>
  <a href="https://github.com/ichwars/PrintOps/actions/workflows/security.yml"><img src="https://github.com/ichwars/PrintOps/actions/workflows/security.yml/badge.svg?branch=main" alt="Security audit status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/ichwars/PrintOps?style=flat-square" alt="AGPL-3.0 license"></a>
</p>

<p align="center">
  <a href="#built-on-bambuddy">Origin</a> ·
  <a href="#bambuddy-and-printops">Comparison</a> ·
  <a href="#available-today">Capabilities</a> ·
  <a href="#where-printops-is-going">Direction</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#release-integrity">Release integrity</a> ·
  <a href="https://printops.mysyslab.de/en/">Website</a> ·
  <a href="https://printops.mysyslab.de/en/wiki/">Wiki (EN)</a> ·
  <a href="https://printops.mysyslab.de/de/wiki/">Wiki (DE)</a>
</p>

PrintOps brings the operational work around 3D printing into one place. It
combines a proven Bambu printer-management foundation with projects, inventory,
procurement, costing, customer, order, and document workflows. You can start
with one printer at home and keep the same platform as the work grows into a
farm or a business.

## Built on bambuddy

**PrintOps stands on the foundation created by
[maziggy](https://github.com/maziggy). His idea, creativity, and sustained work
turned Bambu printer management into a capable self-hosted platform with
[bambuddy](https://github.com/maziggy/bambuddy). We are sincerely grateful for
that foundation.**

**PrintOps is an independent fork. It preserves bambuddy's proven
printer-management core while pursuing a broader goal: connecting printing with
materials, costing, customers, orders, and business documents in one coherent
operations platform.**

The repositories now evolve independently, so their releases, migrations,
interfaces, and feature compatibility can diverge over time.

## bambuddy and PrintOps

The projects share a technical lineage but follow different product directions.
This comparison is about focus, not about declaring a winner.

| Area | bambuddy | PrintOps |
| --- | --- | --- |
| **Core purpose** | A self-hosted command center for Bambu printers and print farms | A broader operations platform built around 3D-print production |
| **Code lineage** | The original project and upstream foundation | An independent fork whose domain models, migrations, APIs, and workflows evolve separately |
| **Printer workflows** | The primary product focus | Retained as the operational production core |
| **Operational scope** | Deep printer control, automation, queues, archives, files, and fleet workflows | Extends printer operations with warehouse, procurement, costing, customer, order, and document workflows |
| **Interface** | A feature-rich printer command center | A separate PrintOps identity and navigation organized around Printers, Projects, Warehouse, and Orders |
| **Best fit** | Users primarily seeking deep Bambu printer control and automation | Hobbyists, farms, businesses, and developers who want production connected to the work around it |
| **Direction** | Continued depth in printer management and automation | An end-to-end flow from model and material to production, delivery, and compliant documents |

PrintOps is more than a visual rebrand, but that does not make bambuddy the
wrong choice. bambuddy remains a strong, focused project for users whose
primary need is printer control and automation.

## Who PrintOps is for

- **Hobbyists** get local control, useful automation, organized projects, and an
  inventory that can grow with the workshop.
- **Print-farm operators** get a shared view of printers, queues, files,
  materials, maintenance, and production work.
- **Small businesses** can manage stock, purchasing, costing, customers,
  quotations, orders, and business documents in PrintOps.
- **Developers** get an AGPL-licensed, self-hosted Python and TypeScript codebase
  with automated tests, API-oriented services, and room for integrations.

## Available today

### Printer and production operations

- Real-time printer monitoring and control, queues, scheduling, archives,
  profiles, maintenance, cameras, and notifications.
- Projects and file-library workflows, including optional server-side slicing
  and reusable slicing pipelines.
- Multi-printer and print-farm workflows carried forward from the shared
  bambuddy foundation and adapted as PrintOps evolves.

### Warehouse and procurement

- Filament inventory plus structured storage locations and stock visibility.
- Material inventory for purchased parts, hardware, and consumables.
- Physical and reserved stock tracking, opening balances, minimum-stock signals,
  and auditable stock movements.
- Central supplier records with preferred and alternative procurement offers,
  package quantities, prices, links, and lead times for material and filament.
- Stock forecasts and replenishment needs for materials and finished goods,
  saved shopping lists, purchase orders, and partial goods receipts.

### Orders and business documents

- Business profiles, customer records, and permissions.
- Capture customer enquiries and calculate material, machine, labor, and overhead
  costs in a shared costing workspace.
- Create quotations from approved costing revisions. Accepting a quotation
  creates an order, a draft order confirmation, and stock reservations.
  The order tracks confirmed production quantities.
- Business documents include quotations, order confirmations, delivery notes,
  invoices, corrections, credit notes, and reminders. Version history and
  audit logs record changes and approvals.
- Generate XRechnung and ZUGFeRD e-invoices with offline validation before
  issuance.
- The Business Dashboard shows order values, payments, and costs.

### Platform

- Local, self-hosted operation with persistent data under your control.
- A Python/FastAPI backend and React/TypeScript frontend with REST and real-time
  interfaces.
- Modular printer API routers with CI-enforced Python size budgets, keeping the
  printer-control surface maintainable as the fork grows.
- Role-based permissions, API keys, integrations, responsive layouts, and a
  multilingual interface.
- TOTP secrets and OIDC client secrets are encrypted at rest by default.
  Writing new secrets in plaintext requires an explicit recovery opt-in.

## Where PrintOps is going

- Link order requirements more closely to purchasing and carry confirmed
  production quantities through to delivery and invoicing.
- Expand production capacity planning across printers, projects, and orders.
- Make navigation and recurring actions more consistent across printers,
  projects, warehouse, orders, and settings.

## Quick start

The supported installers configure PrintOps, persistent data, and logs. Docker
is the recommended deployment method.

**Linux or macOS:**

```bash
curl -fsSL https://raw.githubusercontent.com/ichwars/PrintOps/main/install/docker-install.sh -o docker-install.sh
chmod +x docker-install.sh
./docker-install.sh
```

**Windows PowerShell (Docker):**

```powershell
powershell -ExecutionPolicy Bypass -Command "iwr -useb https://raw.githubusercontent.com/ichwars/PrintOps/main/install/docker-install.ps1 -OutFile docker-install.ps1; .\docker-install.ps1"
```

Open `http://localhost:8000` after installation. Docker Desktop cannot provide
LAN printer auto-discovery, so Windows and macOS users may need to add printers
by IP. The [installation guide](https://printops.mysyslab.de/en/wiki/installation/) covers Docker and
native installs, including the [Windows x64 setup wizard](https://printops.mysyslab.de/en/wiki/installation/#windows).

On first launch, open the setup page and read `.setup-code` in the server's
PrintOps data directory. With the default Docker Compose service, run
`docker compose exec printops cat /app/data/.setup-code` from the directory
with your Compose file. Enter the code in the browser to complete setup.
Complete initial setup before restoring a backup. Managing users and groups
requires a signed-in administrator.

To re-enable authentication, generate a fresh code on the server as the
PrintOps service user with `python -m backend.app.core.setup_credential`.
For Docker Compose, run
`docker compose exec printops python -m backend.app.core.setup_credential`.
Read the new code from the same file and enter it on the setup page.

For a native Windows service installation, an administrator can read the code
from `%SystemRoot%\System32\config\systemprofile\PrintOps\.setup-code`.
Follow the [Windows recovery instructions](installers/windows/README.md#first-setup-and-authentication-recovery) for that service.

## Document Layouts and PDF Evidence

Settings → Orders & Calculation → Format & Preview provides a versioned,
structured editor for all commercial-document layouts. It renders genuine
multi-page A4 or Letter PDFs on the left and keeps the compact layout controls
on the right. Draft changes autosave; only blocker-free, validated versions can
be published.

The same offline renderer is used for previews, final PDFs and external
snapshot exports. Final commercial PDFs are PDF/A-3u. ZUGFeRD keeps the PDF as
the original with validated XML attached; XRechnung keeps the XML as the
original and labels its PDF as a separate visual copy. Layout assets, issued
artifacts, XML evidence and validation reports are included in local and
private-Git backups with SHA-256 receipts.

WeasyPrint and veraPDF are pinned build/runtime components. Production and
installer builds must stage them before startup; PrintOps never downloads a
renderer or validator while processing a document. The readiness endpoint
/api/v1/document-render/readiness reports the installed versions and blocks
final release when a required component is unavailable.

## Release integrity

Windows installer releases are currently unsigned. Windows SmartScreen may show
an unknown-publisher warning until the project adopts a practical code-signing
provider. Release assets are still built by GitHub Actions from this
repository, published with SHA-256 checksums, and covered by GitHub artifact
attestations where the workflow supports them.

Committers and reviewers are the maintainers with write or administrative
access to the [PrintOps repository](https://github.com/ichwars/PrintOps).

PrintOps is a local, self-hosted application. Fresh installations check GitHub
for available PrintOps updates by default on page load and then hourly; this
can be disabled in Settings. Other outbound connections happen only when the
person installing or operating PrintOps configures or requests them, such as
printer access, Bambu Cloud login, Spoolman, smart plugs, notification
providers, backups or release downloads.

## Development

The backend uses Python, FastAPI, and SQLAlchemy. The frontend uses React,
TypeScript, and Vite.

```bash
# Backend
python -m venv .venv
# Activate .venv for your shell, then:
pip install --require-hashes -r requirements-dev.lock.txt
uvicorn backend.app.main:app --reload --host 0.0.0.0 --port 8000 --loop asyncio

# Frontend, in a second shell
cd frontend
npm install
npm run dev
```

The frontend development server runs on `http://localhost:5173` and proxies API
requests to the backend. The production frontend build is written to `static/`,
where the backend serves it.

The checked-in `static/` bundle also supports native updates without `npm`.
Release preparation rebuilds it from current sources and removes obsolete output.
See [repository files and generated output](docs/repository-layout.md) for what
belongs in Git and what stays local.

Read [CONTRIBUTING.md](CONTRIBUTING.md) for prerequisites, issue and pull-request
workflow, code style, internationalization, permissions, tests, and required
documentation updates.

## Project status

PrintOps is under active development. The [release notes](https://github.com/ichwars/PrintOps/releases)
list changes in each published version.

## Documentation and contributing

- [Website (English)](https://printops.mysyslab.de/en/) · [Website (Deutsch)](https://printops.mysyslab.de/de/)
- [Wiki (English)](https://printops.mysyslab.de/en/wiki/) · [Wiki (Deutsch)](https://printops.mysyslab.de/de/wiki/)
- [Installation](https://printops.mysyslab.de/en/wiki/installation/) · [Windows setup](https://printops.mysyslab.de/en/wiki/installation/#windows) · [Updating PrintOps](https://printops.mysyslab.de/en/wiki/reference/updating/)
- [Repository documentation](docs/README.md)
- [Contributing guide](CONTRIBUTING.md)
- [Code of Conduct](CODE_OF_CONDUCT.md)
- [Security policy](SECURITY.md)

Contributions are welcome. Start with an issue so scope and direction can be
agreed before implementation.

## Contributors

- [ichwars](https://github.com/ichwars)
- [xeonixo](https://github.com/xeonixo)
- [Codex](https://github.com/codex)

See the [full contributor list](https://github.com/ichwars/PrintOps/graphs/contributors).

## License, origin, and independence

PrintOps is licensed under the [GNU Affero General Public License v3.0](LICENSE).
When you distribute a modified version or provide access to it over a network,
the corresponding source must be made available under the terms of the AGPL.

PrintOps is an independent fork of bambuddy. It is not affiliated with,
maintained by, or endorsed by Bambu Lab. Bambu Lab, Bambu Studio, MakerWorld,
and related names are trademarks of their respective owners.
