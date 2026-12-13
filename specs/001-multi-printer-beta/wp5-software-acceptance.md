# WP5 · Softwareabnahme

## Gerätefreigabe

Die geprüften Auftrags- und Bedienwege sind für einzelne Roh-G-Code-Dateien und einen konkret gebundenen Single-Tool-Profilstand vorgesehen. Die Schreibfreigabe ist pro Profil leer, bis die Kombination für den vorgesehenen Einsatz freigegeben wird. Die Lesevorschau und das Vormerken von Bibliotheksdateien verwenden die bestehende Live-Freigabe in den App-Einstellungen.

Deaktivieren unterbindet neue Aufträge am Gerät. Softwarefälle haben den Widerruf vor dem Start, während der Übertragung und den weiterhin gesicherten unklaren Versuch belegt. Beobachtungen bereits begonnener Versuche können im laufenden System weiter aufgelöst werden. Ein Vollrestore erhält Profile, Versuche und Verlauf, schaltet die Vorschau aus und widerruft Schreibfreigaben. Damit sendet eine Wiederherstellung in einem anderen Netz keinen automatischen Start und nimmt gespeicherte Auftragsbeobachtungen erst nach neuer Freigabe auf.

## Gezielte Prüfungen vom 13. Dezember 2026

- SQLite-Regressionslauf mit Gerätescope, Rohdatei, Wait-Zuständen, Bestandswarteschlange, Drucklog, Archiv und Vollbackup. 105 bestanden, vier übersprungen. Zusätzliche Route- und Adapter-Fälle decken die standardmäßig gesperrte Freigabe und den Widerruf vor dem Upload ab.
- Isoliertes PostgreSQL 16 mit realen Datenbankverbindungen. 46 bestanden, drei übersprungen. Abgedeckt waren unter anderem konkurrierende Claims, Wiederanlauf, Drucklogspalten sowie der Vollbackup-Transport. Die zuletzt geänderten Preview-, Monitor- und Archivpfade wurden erneut mit PostgreSQL geprüft. 20 bestanden und einer wurde übersprungen.
- Source-Size-Budget, Dependency Boundaries, Ruff und statische Typprüfung bestanden. Die Browserprüfung bestätigte Auftragsstatus und Klärungsdialog. Der Produktionsbuild hielt die Browser-Baseline ein. Die korrigierte Frontend-Fassung bestand den vollständigen Lauf mit 4.422 Tests in 413 Dateien, die Parität aller zwölf Sprachkataloge und drei Prüfungen der Mocker-Konfiguration. Im Backend-Volltest des WP3/WP4-Zwischenstands bestanden 13.861 Fälle und 217 wurden übersprungen. Fünf PDF-Fälle scheiterten beim Setup an fehlendem Pango. Der Konfigurationstest erfasste zwei Variablen des Teststarts. Im isolierten Testcontainer mit Pango und bereinigter Umgebung bestanden beide betroffenen Module am aktuellen Softwarestand mit zusammen zehn Tests. Ein einzelner vollständiger Backend-Lauf des aktuellen Stands steht aus. Die aktuelle gezielte SQLite-Prüfung mit Vorschau-API, Dateitransport, Monitor, Wiederanlauf und beiden folgenden Adaptern umfasste 53 bestandene Fälle. Die bestehende Update-API-Prüfung mit simulierter Release-Quelle bestand 47 Fälle.
- `test_security.sh --full` meldete bei Bandit keine Befunde mittlerer oder hoher Schwere. Das NPM-Audit bestand. Das Audit des lokalen Entwicklungs-Venv meldete 30 Hinweise für ein einzelnes Paket, das in beiden verwendeten Produktionsimages fehlt. Ein separater Audit des Beta-Produktionsimages prüfte 103 installierte Python-Paketstände mit den Projektausnahmen und meldete keine Treffer. CodeQL und Trivy wurden wegen fehlender lokaler Werkzeuge übersprungen.
- Der lokale Produktionscontainer des WP5-Stands wurde gebaut und als Benutzer `1000:1000` gestartet. `/health` und `/api/v1/auth/status` lieferten verwertbare Antworten. Lokale Image-ID `sha256:4454835c3a916b3d73ee4b2db0c9f368174c0730b1886a7f9e1df9ded7ed4e9e`. Die Prüfung erfolgte mit veröffentlichtem Port ausschließlich auf Loopback. Das CI-Artefakt, die Erkennung einer Vorabversion und die Rückkehr zum vorherigen Stand brauchen die vorgesehenen Release-Prüfungen.

## Rückkehrprobe für SQLite und PostgreSQL 16

Die isolierten Produktionscontainer verwendeten die Vor-Beta-Revision `eaf10ea2c` und den geprüften Softwarestand `c2793fbdc`. Das lokale Produktionsimage für diesen Stand hat die Image-ID `sha256:633eba16d6ad2616df3de167a97612bd4a879acd9f9ab5682575b8329a1ff8e7`.

Beide Durchläufe begannen mit einer instanzspezifischen Sicherung und einem synthetischen P2S-Eintrag. Nach dem Upgrade waren dessen ID und Einstellungen erhalten und die Betatabellen hinzugefügt. Anschließend wurde die SQLite-Datei in einem getrennten Volume beziehungsweise der PostgreSQL-Dump in einer getrennten Datenbank wiederhergestellt. Die ältere Version startete jeweils mit funktionierender Health- und Auth-API. Der vorherige Druckereintrag war vorhanden. Ein nach dem Upgrade geänderter Testwert blieb im separat gehaltenen Beta-Datenstand sichtbar. Die Rückkehrschritte sind in der [Beta-Anleitung](../../docs/moonraker-beta.md#auf-die-version-vor-der-beta-zurückkehren) dokumentiert.

## Latenz der gemeinsamen Statusabfrage

Lokaler A/B-Lauf mit getrennter Simulator- und App-Ausführung, dateibasiertem SQLite und 120 Stichproben je Phase bei 1 Hz. Die aktive Phase enthält einen simulierten P2S und neun weitere Statusquellen mit zwei absichtlichen HTTP-Timeouts. Beide Phasen lieferten in allen 120 Stichproben laufenden Bambu-Status. Der aktive Referenzstatus blieb frisch.

| Phase | Median | p95 | Maximum |
| --- | ---: | ---: | ---: |
| Beta aus | 18,958 ms | 30,849 ms | 38,759 ms |
| Beta ein | 24,458 ms | 44,268 ms | 52,640 ms |

Der Aufschlag von 43,5 % liegt über dem 20-%-Budget. Die Diagnose mit je 32 Stichproben bei 1 Hz ergab p95 von 33,350 ms aus, 36,860 ms ein mit Geräteabfragen und 29,834 ms ein mit neun gespeicherten Zuständen bei pausierten Abfragen. Mit aktivem Polling stieg auch p95 des internen Bambu-Abschnitts auf 5,032 ms. In der Cache-Gegenprobe lag er bei 2,001 ms. Der kurze Lauf grenzt die Last durch gleichzeitig laufende Geräteabfragen ein. Seine Streuung lässt keine feste absolute Verbesserung ableiten.

Der gemeinsame Abruf lädt nur die für die Ansicht benötigten Felder zusammen mit dem Live-Schalter. Die Authentifizierung und der Gerätescope werden weiterhin ausgewertet. Das Hintergrund-Polling verwendet einen eigenen Event-Loop, der beim Deaktivieren ausstehende Abfragen abbricht. Die Wiederholung verwendete dieselbe Stichprobenzahl und denselben Simulatoraufbau.

| Phase nach Änderung | Median | p95 | Maximum |
| --- | ---: | ---: | ---: |
| Beta aus | 15,882 ms | 34,603 ms | 46,444 ms |
| Beta ein | 14,310 ms | 32,173 ms | 45,248 ms |

Der Aufschlag beträgt in dieser Messung −7,0 %. Das relative 20-%-Budget ist in diesem Simulatorlauf eingehalten. Der simulierte P2S lieferte in beiden Phasen in 120 von 120 Stichproben laufenden Status. Der Referenzstatus blieb frisch. Wegen der Streuung der Basiswerte ergibt sich daraus kein allgemeiner Geschwindigkeitsgewinn. Die physische Abnahme bleibt offen.

## Offene Freigaben

Es steht kein physischer Moonraker-Referenzdrucker zur Verfügung. Die konkrete Modell-, Firmware-, Slicer- und API-Kombination sowie der Mischbetrieb mit dem P2S bleiben deshalb offen. Referenzdaten, Abnahmeumfang und Rücknahmeweg stehen in der [Hardwarematrix](../../docs/hardware-acceptance.md#moonraker-datei--und-auftragsbeta) und im [Prüfplan](quickstart.md). Eine veröffentlichte Vorabversion, ausgelieferte Schreibfreigaben und die Rückkehrprobe mit einem tatsächlich ausgelieferten Release stehen aus.

Die lokale Beta-Anleitung enthält Einrichtung, Rechte, Kamera, Roh-G-Code, Queue, Klärung und Wiederherstellung. Das in der Beitragsdokumentation verlinkte Wiki-Repository war über den Projektzugang nicht erreichbar. Für PrintOps ist das native GitHub-Wiki deaktiviert. Die Freigabeinformationen bleiben bis zur Klärung der Wiki-Ablage in der [Projektanleitung](../../docs/moonraker-beta.md).
