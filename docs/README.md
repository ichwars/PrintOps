# PrintOps-Dokumentation

Dieser Ordner enthält dauerhaft gepflegte Projekt- und Betriebsdokumentation.
Kurzlebige Session-Übergaben, Agentenpläne, Testprotokolle und nicht referenzierte
Screenshots gehören nicht in das Repository.

<a name="geplanter-ausbau"></a>

## Dokumentationsübersicht

| Thema | Dokument | Inhalt |
| --- | --- | --- |
| Integration | [App-Nachrichten](app-notifications.md) | Eigene API-Schlüssel, freigegebene Kanäle, Druckerbereiche und Zustellgrenzen |
| Integration | [Inhalt von Benachrichtigungen](notification-content.md) | Optionale Einstellungen für Benachrichtigungskanäle |
| Integration | [Home Assistant MQTT Discovery](home-assistant-discovery.md) | Drucker und AMS automatisch anmelden, Status und Ereignisse auswerten |
| Authentifizierung | [Administratorzuordnung](authentication/administrator-membership.md) | Rollen, Gruppenmitgliedschaft und Schutz des letzten aktiven Administrators |
| Authentifizierung | [Azure Entra ID](authentication/entra-id.md) | OIDC-Anmeldung mit Microsoft Entra ID und standardmäßig verschlüsselte Speicherung des Client-Secrets |
| Authentifizierung | [Kamerazugriff für HTTP-Clients](authentication/camera-credentials.md) | Snapshot und MJPEG mit begrenzten API-Schlüsselrechten |
| Bambu Lab | [Preset Sync API](bambu_lab_preset_sync_api.md) | Referenz der beobachteten Cloud-Endpunkte für Preset-Synchronisation |
| Betrieb | [Docker-Laufzeitsicherheit](docker-runtime-security.md) | Non-Root-Start, PUID/PGID, Capabilities und Volume-Rechte |
| Betrieb | [Druckwarteschlange und Filamentzuordnung](print-queue-dispatch.md) | Druckerwechsel, Filamentbestätigung, externe Spulen, Trocknung und Stapel |
| Betrieb | [Filamentverbrauch und Druckkosten](filament-consumption.md) | Teilverbrauch, Spulenwechsel, Gewichtssperren und Kosten pro Drucklauf |
| Betrieb | [Druckerstatus und Filamentkennungen](printer-status-filament.md) | Gemeinsame AMS-Darstellung, H2D-Zuordnung, AMS Lite und Preset-IDs |
| Betrieb | [Druckervideos und Timelapse](printer-video-files.md) | Dateiauswahl, Streaming-Downloads und größenabhängiges Zeitbudget beim Archivieren |
| Betrieb | [Virtual Printer mit Docker / NAT](virtual-printer-docker-networking.md) | Gemeinsame IPv4-Zieladresse für Discovery und FTPS, Port-Mappings und Beispiele |
| Migration | [Virtual-Printer-FTP-Port](migration-vp-ftp-port.md) | Umstellung des FTP-Ports und erforderliche Migrationsschritte |
| Aufträge | [Auftragsverwaltung](order-management.md) | Unternehmensprofile, Kunden und Berechtigungen sowie Kalkulation, Angebote und Auftragsannahme mit Materialreservierungen |
| Aufträge | [Dokumentverwaltung und E-Rechnung](document-management.md) | Geschäftsdokumente, versionierte PDF-Layouts und Offline-Validierung für XRechnung und ZUGFeRD |
| Aufträge und Lager | [Lexware Office und Warenlager](lexware-integration.md) | Lesende Anbindung, geprüfte Stammdatenübernahme, Belege, Finanzen und Warenbestände |
| Lager | [Lagerorte](storage-locations.md) | Datenmodell und Verhalten strukturierter Lagerorte |
| NFC und Filament | [Mobiler NFC-Ablauf für Fremdspulen](mobile-nfc-spool-workflow.md) | Produktvorschlag für Scan-Link, Smartphone-Tag und AMS-Zuweisung |
| Netzwerk | [Proxy-Modus](images/proxy-mode-diagram.png) | Architekturdiagramm des Proxy-Modus |
| Drucker | [Wartungsverlauf](maintenance-history.md) | Zurücksetzen mit Notiz, Verlauf pro Aufgabe und CSV-Export |
| Slicer | [Filamenteinstellungen je Slot](slice-filament-settings.md) | Düsentemperatur und Flussverhältnis für den aktuellen Slice |
| Sicherheit und Release | [Release-Integrität und wöchentliche Wartung](release-security.md) | Security-Prüfungen, automatische Patch-Releases und Artefaktnachweise |
| Sicherheit | [Alert-Triage 2026-07-23](security-alert-triage-2026-07-23.md) | Befund und Disposition der bereinigten GitHub-Sicherheitswarnungen |
| Betrieb | [Druckbetrieb, Spulen und Geräte / Printing, spools and devices](bambuddy-november-2026.md) | Einzelaufträge, SpoolBuddy, AMS 3H, Kamerawand, WLED und Profilvorgaben (DE/EN) |
| Betrieb | [Brother-QL-Etikettendruck / Brother QL label printing](brother-ql-label-printing.md) | Netzwerkkonfiguration, Rollenformate und Druckerbestätigung (DE/EN) |
| Druckbetrieb | [Aufgaben in der Druckwarteschlange](queue-tasks.md) | Blockierte Aufträge und nächste Schritte pro Drucker |
| Upstream | [Wöchentliche Telegram-Auswahl](upstream-integration-guard.md#wöchentliche-telegram-auswahl) | Aktuelle Änderungen, Prioritäten und Prüf-Issues per Nummernbereich |
| Upstream | [Gesamtabgleich 2026-10-11](upstream-comparison-2026-10-11.md) | Historische Funktions- und Korrekturmatrix mit fünf Kategorien, Prioritäten und vollständiger Commit-Liste |
| Upstream | [Umsetzung 2026-10-11](upstream-implementation-2026-10-11.md) | Umsetzung der 36 wichtigen und fehlenden Punkte auf eigenem main, erhaltene PrintOps-Funktionen und Prüfergebnisse |
| Bedienung | [Neue Druck-, Lager- und Dateifunktionen](upstream-features-guide.md) | Qualitätsbestätigung, Materialnummern, Warnungen, Etiketten, Dateivorschauen und Druckeralarme bedienen |
| Upstream | [Queue- und Projektfunktionen 2026-08-27](upstream-queue-project-evaluation-2026-08-27.md) | Bewertung, Abgrenzung und Folgeissues für optionale Bambuddy-Funktionen |
| Upstream | [Slicer-Funktionen 2026-08-27](upstream-slicer-evaluation-2026-08-27.md) | Nutzen-, Plattform- und Wartungsbewertung optionaler Bambuddy-Slicer-Funktionen |
| Upstream | [H2C- und Home-Assistant-Funktionen 2026-08-27](upstream-h2c-home-assistant-evaluation-2026-08-27.md) | Gerätebestand, Sensorzustände, Interlock-Fallbacks und Folgeissues |
| Betrieb | [H2C-Nozzle-Mapping-Audit](h2c-nozzle-mapping-dispatch-audit.md) | Software-Sicherheitsgrenze und Hardware-Freigabenachweis für physische H2C-Düsen-IDs |
| Drucker | [Geräteabnahme und Telemetrie-Nachweise](hardware-acceptance.md) | Issue-Kriterien, Firmware-Vergleiche, lesende Erhebung und anonymisierte Hardware-Nachweise |
| Drucker | [Moonraker-Beta](moonraker-beta.md) | Vorschau und Kamera einrichten, Roh-G-Code vormerken, Auftragsstatus klären und zur Vor-Beta-Version zurückkehren |
| Drucker | [PrusaLink-Beta](prusalink-beta.md) | Eigene Lesevorschau einrichten, Roh-G-Code vormerken und Auftragsstatus prüfen |
| Drucker | [OctoPrint-Beta](octoprint-beta.md) | Lokalen Host anbinden, Roh-G-Code vormerken und Auftragsstatus prüfen |
| Entwicklung | [Eingebettete Sidebar-Apps](sidebar-apps.md) | Theme-Nachrichten, Navigation, Origins und Sitzungsgrenzen |
| Entwicklung | [Modellanbieter](model-providers.md) | MakerWorld-Import, Anbieter-Vertrag, Berechtigungen und HTTP-Lebenszyklus |
| Entwicklung | [README Editorial Guide](readme-editorial-guide.md) | Zielgruppen, Positionierung und Regeln für die zentrale Projekt-README |
| Entwicklung | [Python-Abhängigkeiten](dependency-locking.md) | Hashgesicherte Runtime-/Entwicklungs-Locks, Python-Mindestversion und gezielte Sicherheitsupdates |
| Entwicklung | [Dateien und Auslieferungsbuild](repository-layout.md) | Repository-Hygiene, lokale Artefakte und das benötigte native Frontend-Bundle |
| Release | [Version 1.2.8.7](releases/1.2.8.7.md) | Sicherheitsupdates, Drucker, Slicer und Bedienung (DE/EN) |
| Release | [Version 1.2.8.5](releases/1.2.8.5.md) | i18next-Sicherheitsupdate, Warenlager, Aufträge und Bedienoberfläche (DE/EN) |
| Release | [Version 1.2.8.4](releases/1.2.8.4.md) | Warteschlange, SpoolBuddy, H3C/AMS 3H, Kamera und Wiederherstellung (DE/EN) |
| Release | [Version 1.2.8.3](releases/1.2.8.3.md) | Bambuddy-Abgleich, Sicherheitskorrekturen und Docker-Upgrade |
| Release | [Version 1.2.8.2](releases/1.2.8.2.md) | Security-Patch für optionalen nativen Slicer und Entwicklungsumgebungen |
| Release | [Version 1.2.8.1](releases/1.2.8.1.md) | Security-Patch für Frontend, Python, Container und Windows-PDF-Renderer |
| Release | [Version 1.2.8.0](releases/1.2.8.0.md) | Neuerungen seit 1.2.7.9, Upgrade-Hinweise, Grenzen und Veröffentlichungsschritte |
| Browser | [Browser-Kompatibilität](browser-compatibility.md) | Safari-16-Syntaxbaseline, README-Markdown und Grenzen der PDF-Vorschau |
| Bedienung | [Einstellungen, Übersicht und Business](settings-and-dashboard-controls.md) | Vorgaben, Kataloge, Zeiträume und Kartenlayouts (DE/EN) |
| Bedienung | [Touch und Tastatur](touch-and-keyboard-controls.md) | Sichtbare Karten-/Zeilenaktionen, Ordnermenüs und Fokusnavigation |
| Drucker | [Tägliche AMS-Trocknung](scheduled-ams-drying.md) | Fähigkeiten, Zeitzonen, Reservierungen und unbestätigte Starts |

Die allgemeine Projektübersicht, Installation und erste Schritte stehen in der
[README im Projektstamm](../README.md).

## Regeln für neue Dokumentation

- Nur Inhalte aufnehmen, die nach Abschluss einer Arbeit weiterhin als Referenz
  dienen.
- Dateinamen in `kebab-case` wählen und neue Dokumente in dieser Übersicht
  verlinken.
- Repository-relative Links verwenden; absolute lokale Dateipfade sind nicht
  zulässig.
- Dauerhafte Abbildungen unter `docs/images/` ablegen und aus mindestens einem
  Dokument referenzieren.
- Session-Übergaben, Agentenpläne, Design-QA-Belege, temporäre Testpläne und
  Werkzeugprotokolle lokal halten.
- Bei Änderungen prüfen, ob Aussagen, Versionsstände und Screenshots weiterhin
  zum aktuellen Verhalten passen.
