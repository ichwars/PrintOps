# WP3 · Rohdatei und gerätegebundener Auftrag

Der Upload `POST /library/files?beta_raw_gcode=true` verlangt ein angemeldetes Konto mit Bibliotheks-Upload-Recht, die laufende Beta und einen von PrintOps verwalteten Speicherort. Die Anwendung prüft einzelne `.gcode`-Dateien bis 64 MiB auf Textstruktur und speichert die Originalbytes mit SHA-256. Erkannte Profil-, Düsen- und Materialangaben sind Slicer-Deklarationen. Konflikte und erkannte Werkzeugwechsel bleiben als separate Prüfdaten erhalten. Der reguläre 3MF-Auftrags- und Archivpfad bleibt gesondert prüfbar.

Der Rohdatei-Archivpfad liest die Datei innerhalb des verwalteten Speicherbereichs neu und prüft SHA-256. Er hält Originalbytes, Dateiherkunft, Besitzer und Drucker fest. Die archivierte Kopie bleibt prüfbar, wenn die Bibliotheksdatei später geändert wurde. Wiederverwendung ist an Datei, Inhalt, Besitzer, Projekt und Ziel gebunden. Aus der Datei geschätzte Masse wird ohne Laufbeleg nicht als Materialverbrauch gebucht.

## Prüfnachweise vom 13. Dezember 2026

- 119 Backend-Tests deckten den Rohdatei-Upload, die herkömmlichen Queue-Pfade sowie vorhandene Archiv- und Kalkulationsaufrufer ab.
- Sechs Backend-Tests prüften das Rohdateiarchiv einschließlich paralleler Wiederverwendung, getrennter Besitzer, unveränderter Kopie nach einer Bibliotheksänderung und manipuliertem Dateipfad.
- 107 Frontend-Tests in zwei vorhandenen Suiten bestanden. TypeScript, bereichsbezogener ESLint und die Parität aller zwölf Sprachdateien waren erfolgreich.

## Gerätebindung und persistenter Versuch

Ein Administrator hinterlegt am gewählten Drucker Slicer-Profilname, Slicer-Druckermodell und Düsendurchmesser. Beim Vormerken in den Dateidetails verknüpft PrintOps exakt eine Datei, deren SHA-256, die gemeinsame Drucker-ID, den Profilstand, das eingelegte Material und die Plattenbestätigung. Fehlende Angaben bestätigen Konten mit Änderungsrecht für das Gerät. Widersprüche, Mehrwerkzeug-Angaben, ein anderes Ziel und abgelaufene Profilstände werden abgelehnt. Wechsel des Ziels oder Schlüssels widerruft den Profilstand. Ein gespeicherter Auftrag bleibt manuell vorgemerkt. Wiederholen aus Archiv oder Queue-Verlauf wählt aus der archivierten Originaldatei einen neuen gerätegebundenen Auftrag mit neuer Platten- und Materialbestätigung. Herkömmlicher Start, Bearbeiten, Duplizieren und Batch-Zuordnung können die Bindung nicht umgehen.

Ein eigener Versuch reserviert Drucker und Auftrag in der Datenbank. Die Dateikopie geht ohne Autostart an einen pro Versuch eindeutigen Pfad. Vor der Startanfrage prüft PrintOps den Dateidigest am Ziel und den frischen Gerätezustand. Nur die Sitzung, die das Startfenster dauerhaft speichert, sendet den Start. Eine fehlende Antwort hält die Gerätesperre. Die Bestätigung der Schnittstelle ist vom beobachteten Druckstart getrennt. Der Geräteadapter verwendet die gebundene Netzwerkadresse des Zielsystems und den pro Versuch eindeutigen Dateipfad, den er unmittelbar vor jedem Befehl erneut prüft.

61 weitere Backend-Tests einschließlich Dateiveränderung, belegtem Drucker, verlorener Antwort und Deaktivierung während des Uploads bestanden. 127 UI-Tests für Bibliothek, Queue und Geräteübersicht bestanden, ebenso TypeScript und ESLint für den bearbeiteten Bereich. Die komplette Integration in Bedienung und Wiederanlauf ist in [Aufgaben](tasks.md) getrennt aufgeführt. Eine Gerätefreigabe am Referenzgerät findet für diese Beta nicht statt; maßgeblich sind die Softwarenachweise.
