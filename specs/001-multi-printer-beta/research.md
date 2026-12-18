# Technische Entscheidungen und Quellen

## D1 · Gemeinsame Adapterschicht

Lesende Statusabfragen, Dateiübertragung und Druckbefehle verwenden je Gerät
einen Adapter mit validiertem, fest gebundenem Netzwerkziel. Beobachtungen
werden im Hintergrund aktualisiert und über einen gemeinsamen Leseweg mit
gerätebezogener Zugriffskontrolle ausgeliefert. Die Warteschlange nutzt
PrintOps-Geräte-ID, Auftragsreservierung und Materialprüfung.

Die Simulationen prüfen unter anderem veraltete Gerätebeobachtungen, Ausfall
und Wiederverbindung, eindeutige Dateipfade und Job-IDs, ausbleibende
Startantworten und wiederholte Endbelege. Der [Schnittstellenvertrag](contracts/printer-integration.md)
beschreibt die unterstützten Abläufe. Der [Abnahmeplan](rollout.md)
enthält den getrennten Nachweis mit realer Hardware.

## D2 · Native lokale Schnittstellen und nachweisbare Teilnahme

| Provider | Belegte Schnittstellen und Entscheidung | Grenze der ersten Freigabe |
| --- | --- | --- |
| Moonraker | `server.info`, verfügbare Klipper-Objekte und Status, HTTP-Datei-Upload zu `gcodes` ohne Start, ausdrückliche Druckaktionen, History mit Job-ID, Pfad und Zeit. Für den ersten Ablauf begrenztes Polling und History-Abgleich. | Klipper muss betriebsbereit sein. History oder gleichwertige positive Endevidenz für den Dispatch nachweisen. OEM-Forks nur mit dokumentierter Konfiguration. |
| PrusaLink | Moderne lokale Buddy-API. Lesender Auth-Probe, aktueller Speicher, Upload und Start separat, frische Job-ID für Jobaktionen. Upload streamen und leere/fehlende Jobantwort eindeutig behandeln. | Eine belegte Geräte-/Firmwarekombination. `.bgcode` nur nach separater Validierung derselben Abnahmematrix. Legacy/Cloud gesondert bewerten. |
| OctoPrint | Versions- und Schlüsselprüfung, separater Druckerzustand, lokale Hostdatei, explizite Jobbefehle. Abschluss anhand eindeutig zugeordneter Ereignisse oder gleichwertiger Belege. | Eine belegte Host-API-Familie und Firmware. Nach einem Ereignisverlust bleibt ein nicht belegbarer Abschluss zur Prüfung. API-Version 2.0 wird separat gegen dokumentierte Änderungen geprüft, falls sie Ziel der ersten Freigabe ist. |

Fluidd und Mainsail nutzen dieselbe Moonraker-Schnittstelle. Das vermeidet mehrere Adapter für dieselbe Transportfamilie. Klipper-Drucker ohne erreichbaren Moonraker sowie weitere native OEM-Integrationen benötigen einen eigenen Nachweis. Elegoo SDCP ist ein geeigneter Kandidat für eine spätere Welle, mit eigener Status-/Datei-/Jobprüfung.

## D3 · Identität des Geräteauftrags

PrintOps bindet jeden Startversuch an eine eindeutige Datei, den tatsächlichen
Gerätejob und den passenden Zeitbezug. Eine alte Historie oder hoher Fortschritt
allein reichen für einen Abschluss nicht aus. Bestehende Regeln zur Wiederaufnahme
anderer Druckerabläufe gelten weiter.

## D4 · Rohdateien und Materialprüfung

Der bestehende Uploadvalidator hat Aufrufer in Bibliothek, Archiv und Kalkulation. Die Beta erhält eine begrenzte Zulassung an der Bibliotheksgrenze. Bestehende Größen-, Inhalts-, Pfad- und 3MF-Schutzregeln behalten ihre bisherigen Aufrufer. Roh-G-Code verwendet eigene Metadaten ohne erfundene Plattennummern. Inhaltshash, Quelldatei, Herkunft und vorhandene Archivschutzregeln bleiben für Wiederholung und geschäftliche Zuordnung erhalten. Fehlende Runtime-Daten über das tatsächlich geladene Material führen bei materialbeschränkten Nutzern zu einem Hold. Dateianmerkungen oder die administrative Dateieignung ersetzen keine Materialevidenz. [Dateivalidator](https://github.com/ichwars/PrintOps/blob/eaf10ea2cd940ab98003ba9ddc374eba2297d1af/backend/app/api/routes/library.py#L236) · [Archivdienst](https://github.com/ichwars/PrintOps/blob/eaf10ea2cd940ab98003ba9ddc374eba2297d1af/backend/app/services/archive.py#L1267) · [Materialpolicy](https://github.com/ichwars/PrintOps/blob/eaf10ea2cd940ab98003ba9ddc374eba2297d1af/backend/app/services/queue_material_policy.py#L141)

## D5 · Berechtigungen, Verbindungsschutz und Betrieb

Eine serververbindliche, live deaktivierbare Provider-Liste steuert die Beta. Geräte werden zunächst lesend zugelassen und danach einzeln für Dispatch freigegeben. Restore hinterlässt die Beta-Schreibfreigabe aus. Bambu-Drucker behalten ihre bestehende Freigabelogik. Beta-Einrichtung und schreibende Befehle setzen wegen der neuen konfigurierbaren Netzwerkziele aktivierte PrintOps-Authentifizierung voraus. Neue Aktionen verwenden Gerätebereich, Dateirechte sowie vorhandene Benutzer- und API-Key-Scope-Grenzen. Validierung und tatsächlicher Verbindungsaufbau bleiben an dieselbe Zieladresse gebunden. Anbieterzugänge werden getrennt von Bambu- und Kamera-Zugangsdaten geführt. Snapshot und Rollback werden auf beiden unterstützten Datenbanken nachgestellt. [Geräterechte](https://github.com/ichwars/PrintOps/blob/eaf10ea2cd940ab98003ba9ddc374eba2297d1af/backend/app/core/auth.py#L1732) · [Bestehende Zielprüfung](https://github.com/ichwars/PrintOps/blob/eaf10ea2cd940ab98003ba9ddc374eba2297d1af/backend/app/services/camera_source_security.py#L150) · [Migrationen](https://github.com/ichwars/PrintOps/blob/eaf10ea2cd940ab98003ba9ddc374eba2297d1af/backend/app/core/database.py#L752) · [Full Backup](https://github.com/ichwars/PrintOps/blob/eaf10ea2cd940ab98003ba9ddc374eba2297d1af/backend/app/api/routes/settings.py#L684)

### Beginn WP6 · PrusaLink

Der erste Adapter liest die moderne lokale API über einen fest gebundenen Endpunkt. API-Schlüssel und HTTP-Digest sind getrennte Konfigurationen. Identifikation, Status, aktuelle Job-ID und verfügbare Speicher wurden mit gezielten Transport-Fixtures geprüft. Ein Jobdetail wird nur bei übereinstimmender aktueller ID zugeordnet. HTTP 204 oder eine geänderte Job-ID löscht diese Zuordnung. Ein fehlender oder schreibgeschützter Speicher erhält keine Ersatzfreigabe. Fünf adapterbezogene Fälle und sieben Monitorprüfungen bestanden.

Für die vorbereitete Übertragung wird der gemeldete, schreibbare Speicherpfad erneut geprüft. Der Adapter sendet Rohdateien ohne Autostart und ohne Überschreiben. Pause, Fortsetzen und Abbruch erfordern eine frische, identisch bestätigte Job-ID. Der dokumentierte aktuelle Job liefert keinen belastbaren Abschlussbeleg, wenn die Verbindung beim Ende verloren geht. PrintOps bietet die Geräteaufnahme mit API-Schlüssel und eine separat aktivierbare Lesevorschau. Maßgeblich sind die Softwarenachweise; wirksam bleiben der Beta-Schalter und die administrative Profilfreigabe je Gerät.

Die Buddy-Firmware meldet `/usb/` als Speicher und liefert zur Datei einen aus dem FAT-Kurznamen abgeleiteten Download. Der Adapter normalisiert den Speicherpfad, prüft Lang- und Kurznamen gegen die Dateimetadaten und liest die Originalbytes über einen engen lokalen USB-Pfad nach. Vor dem dateibezogenen Start müssen Dateigröße, SHA-256, Leerlauf und das Startfenster für den geprüften Kurznamen vorliegen. Zusätzlich liefert der Adapter einen Terminalzustand, solange das Jobdetail mit derselben ID und denselben Datei- und Speicherangaben noch verfügbar ist. Geänderte ID, falscher Speicher, geänderte Bytes oder ein verschwundener Job gelten als fehlende Evidenz. Der gerätebezogene Start und das Terminalergebnis sind mit simulierten Antworten in der gemeinsamen Warteschlange geprüft. Eine Geräteabnahme für Profil-, USB- und Endbelege findet für diese Beta nicht statt; die Softwarenachweise und die ungeprüften Punkte stehen in der [WP6-Abnahme](wp6-prusalink.md).

### Beginn WP7 · OctoPrint

Der Adapter erwartet die mit dem API-Schlüssel gelesene Kompatibilitäts-API `0.1` und die OctoPrint-Identifikation. Der Druckdateivertrag verwendet den vollständigen relativen Pfad und die Herkunft `local`. Ein serverseitiges Upload-Ergebnis bestätigt genau die Datei ohne Autostart. Vor dem Start werden die Bytes auf dem Server mit SHA-256 und Größe abgeglichen. Der Server erhält anschließend nach persistierter Startfreigabe genau einen dateibezogenen Auswahl-/Startaufruf.

Der Dateivertrag für den Wiederanlauf kann auch ohne erhaltenes Push-Ereignis einen einzelnen positiven Druckdatensatz für exakt diese Datei und dieses Zeitfenster lesen. Die gemeinsame Zustandsmaschine verknüpft diesen Beleg mit der versuchsspezifischen Datei und dem gespeicherten Startfenster. Ein negativer Dateizähler allein unterscheidet Abbruch und Fehler nicht. Bei fehlender oder mehrdeutiger Historie bleibt der Versuch offen. Geräteaufnahme, authentifizierter Ereignisempfang und Zuordnung zum gespeicherten Versuch sind im lokalen Softwarestand angebunden. Die Kombination aus Host, Rollen, Proxy und realem Drucker bleibt ungeprüft, weil für diese Beta keine Geräteabnahme stattfindet. Fünf Adapterfälle prüfen unter anderem gleichnamige Dateien in anderen Ordnern, falsche Herkunft, geänderte Bytes und die Wiederverwendung des gespeicherten Startfensters.
