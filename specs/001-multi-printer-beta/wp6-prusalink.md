# WP6 · PrusaLink-Integration

## Umsetzung

Die Lesevorschau besitzt einen eigenen App-Schalter und denselben Drucker- und Kamera-Scope wie die bestehende Vorschau. Die Verbindungsprobe bindet Adresse und Schlüssel an die moderne lokale API. Polling, Verbindungsproben und Kameralesezugriffe werden für den deaktivierten Provider beendet. Bereits begonnene Schreibversuche lassen sich im laufenden System weiter abgleichen.

Die gemeinsame Bibliothek, Archivwiederholung und Queue akzeptieren Roh-G-Code für konfigurierte und aktive Vorschauziele. Die Freigabe des exakten Profilstands gilt zusätzlich für Gerätestarts. Die Software speichert beim Startfenster den verifizierten USB-Kurznamen. Der Langname bleibt eindeutig je Versuch. Datenbank und Queue verhindern einen zweiten Versand nach unklarer Startantwort.

Der Abgleich übernimmt eine Job-ID erst bei aktivem, exakt passendem Lang- und Kurznamen im USB-Stamm. Ein späteres ausdrückliches Ergebnis muss dieselbe ID und Datei belegen. Eine leere Antwort, abweichende ID oder ein anderer USB-Ordner lassen den Versuch offen. Ein belegter Abschluss schreibt Queue, Archiv und Drucklog einmal fort. Dauer und Verbrauch bleiben ohne Messdaten offen.

## Software- und Geräteabnahme

- Der API-Lauf mit simulierten Antworten deckt separate Aktivierung, Scope, Profilbindung, eine abgelehnte Startfreigabe, USB-Ausfall, abweichende Dateibytes und verlorene Startantwort ab.
- Die Fortsetzung mit einem neuen HTTP-Client belegt: Abschluss ohne aktiv beobachtete Job-ID bleibt offen. Ein abweichender Ordner blockiert die Bedienung. Leere und wechselnde Jobdetails schließen den Auftrag nicht. Das später passende Detail schließt genau einmal ab.
- Im ersten gezielten SQLite-Lauf bestanden 50 Tests, vier wurden übersprungen. Mit PostgreSQL 16 bestanden 34 Tests, drei wurden übersprungen. Eine isolierte Migration mit einem vorhandenen unklaren Beta-Versuch erhielt dessen Zustand auf SQLite und PostgreSQL 16 auch nach dem zweiten Start. Nach den abschließenden Prüfungen der Authentifizierungsreihenfolge und des zulässigen Geräte-ID-Bereichs bestanden 26 gezielte Backend-Tests mit vier Übersprüngen sowie der erneute Adapter- und Vorschau-Lauf mit 22 Tests.
- Der parallele Backend-Volltest auf `713e3779e` lief 13:47 Minuten. 14.046 Tests bestanden, 52 wurden übersprungen und vier vorhandene Fälle aus `test_archive_merge.py` schlugen fehl. Alle fünf Fälle dieses unveränderten Moduls bestanden separat auf `713e3779e` und auf dem Stand vor WP6 (`b1268c16f`). Der gezielte Reihenfolgetest mit `test_uploads_to_different_printers_overlap` unmittelbar vor dem Archivmodul reproduzierte dieselben vier Fehler auf beiden Revisionen. Der Scheduler-Test hinterlässt erwartete Aufträge mit Archiv-IDs im Prozessspeicher, die nachfolgende Tests mit frischen Datenbanken erneut vergeben. Nach gezieltem Zurücksetzen dieses Testzustands bestanden alle sechs Fälle der Kombination.
- Ein Kontrolllauf brach wegen einer vollen Testdatenplatte ab. Der abschließende Volltest lief auf `713e3779e` in einem netzlosen Container mit eigenem temporärem Dateisystem. In getrennten Prozessen bestanden fünf Archivtests sowie 14.045 Tests der restlichen Suite. 52 Tests wurden übersprungen. Gesamt: 14.050 bestanden, 52 übersprungen, keine Fehler. Die restliche Suite lief mit vier Workern und `--dist=loadscope` in 29:13 Minuten.
- Frontend auf dem finalen UI-Stand: 331 gezielte Tests, zwölf Sprachkataloge, TypeScript, Lint, Produktionsbuild und Safari-16-Syntaxbaseline bestanden. Im Chromium-Produktionsbuild waren Vorschau, Verbindungsprobe und Formular bei 1.280 und 390 Pixel Breite funktionsfähig. Die Prüfung nutzte synthetische Antworten.
- Physisches Referenzmodell, Firmware, Slicer-Profil, USB-Verhalten und Zeitfenster des Endbelegs stehen aus. Die Schreibfreigabe und `.bgcode` bleiben offen. In PrintOps ist die Lesevorschau mit API-Schlüssel verfügbar.

[Bedienungsanleitung](../../docs/prusalink-beta.md) · [Hardwarematrix](../../docs/hardware-acceptance.md#weitere-beta-adapter) · [Prüfszenarien](quickstart.md#abnahmematrix)
