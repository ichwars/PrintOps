# WP4 · Wiederanlauf und Abschluss

Der Wiederanlauf verarbeitet gespeicherte Versuche. Eine angenommene Startanfrage ist kein Druckbeleg. Ein frischer aktiver Gerätestatus zählt nur mit dem vollständigen, pro Versuch eindeutigen Dateipfad. Ein Abschluss oder ein kurzer Lauf braucht einen zeitlich passenden Jobbeleg des Geräts. Als Beleg zählt ein eindeutiger Eintrag in der Jobhistorie mit dem versuchseigenen Dateipfad und einer Startzeit im Startfenster oder ein weiterhin sichtbares Jobdetail mit derselben beobachteten ID und derselben Datei. Falscher Verzeichnispfad, vergangene Läufe und widersprüchliche Einträge begründen keinen Abschluss. Ein ungeklärter Versuch hält die Geräte- und Auftragssperre. Wird nach einem Neustart lediglich ein abgelaufener Anspruch vor dem persistierten Startfenster gefunden, kann dieser ohne erneuten Start geschlossen werden.

Die Queue unterscheidet angefragt, beobachtet, ungeklärt und abgeschlossen. Pause, Fortsetzen und Abbruch werden erst für einen beobachteten Versuch angeboten. Vor dem Befehl liest der Adapter den aktuellen Gerätejob und vergleicht den vollständigen Pfad. Ein berechtigter Administrator kann einen unklaren Versuch mit frischer Leerlaufbeobachtung und Begründung schließen. Das erzeugt keinen erfolgreichen Druck und schaltet den ursprünglichen Auftrag nicht erneut frei.

Ein bestätigtes Ende schreibt Queue und Drucklog im selben Datenbankvorgang. Der Drucklauf ist eindeutig an die Versuch-ID gebunden. Der Archivbezug bleibt erhalten. Der Bibliothekszähler steigt nur bei einem abgeschlossenen Lauf und auch bei parallelem Polling höchstens einmal. Die Gerätehistorie meldet Filamentlänge in Millimetern. Das Feld für Gramm bleibt ohne belegte Masse leer. Qualitätsurteile bleiben getrennt von der Gerätebestätigung.

## Prüfnachweise vom 13. Dezember 2026

- Getrennte SQLite-Verbindungen beanspruchen einen Drucker und einen Auftrag genau einmal. Eine erneut gestartete Sitzung sendet aus dem gespeicherten Startfenster keinen weiteren Befehl.
- Der Simulator belegte den Wiederanlauf mit beobachtetem Start und mit einem kurzen Lauf, der erst in der Historie auftauchte. Fremder Pfad, alte Historie und konkurrierende Polls erzeugten keine Doppelbuchung.
- Die manuelle Klärung speichert Konto und Begründung, fordert frischen Leerlauf an und erzeugt keinen Drucklog-Eintrag.
- Das Profil bleibt ohne Schreibfreigabe vollständig von Gerätebefehlen getrennt. Der Vollrestore widerruft Schreibfreigaben und deaktiviert die Vorschau. Die Hardware- und Freigabeprüfungen stehen in [WP5](tasks.md#wp5--moonraker-beta-betreiben-und-abnehmen).
