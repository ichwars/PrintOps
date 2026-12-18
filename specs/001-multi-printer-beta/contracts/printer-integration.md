# Vertrag für Drucker, API und Warteschlange

## Interne Druckerschnittstelle

| Operation | Eingabe und Ergebnis |
| --- | --- |
| Lesende Probe | Geprüftes Verbindungsziel und optionaler Zugang. Ergebnis mit Protokollversion, betriebsbereitem Druckerzustand und nachgewiesenen Fähigkeiten. |
| Status | Zustand, Fortschritt, Temperaturen und optionale frische Job-ID, kanonischer Dateipfad, Beobachtungszeit und Generation. Fehlende Werte sind ausdrücklich unbekannt. |
| Upload | Erwartete Quellfassung, versuchsspezifischer Pfad, Größen-/Zeitlimit. Ergebnis ist eine bestätigte Datei am Ziel ohne Startwirkung. Die Dateiprüfung wird dem Dispatch-Versuch zugeordnet. |
| Start | Genau ein Auftrag für den bestätigten Pfad. Ergebnis unterscheidet Annahme, endgültige Ablehnung und Unklarheit. Der Scheduler überwacht nach dem Aufruf unabhängig vom Empfangsergebnis die tatsächliche Identität und den Zustand. |
| Pause, Fortsetzen und Abbruch | Bestätigter Job, frischer Gerätezustand und passende Fähigkeit. Provider mit globalem Befehl unterstützen ihn nur nach frischer Jobprüfung direkt vor Versand. Wechsel oder fehlende Identität sperren den Befehl. |
| Abgleich | Status, Ereignisse und/oder Historie mit exakter Identität. Liefert beobachteten Start, beobachteten Abschluss, belegten Nichtstart oder keine ausreichende Evidenz. |
| Fehler | Unverfügbar, nicht betriebsbereit, Zugang abgelehnt, inkompatibel, nicht unterstützt, belegt abgelehnt, Transport unklar. Stabile Codes für UI und Diagnose. Geräteantworttexte sind untrusted und werden bereinigt bzw. auf definierte Codes abgebildet. |

Jeder Provider implementiert nur Fähigkeiten, die sein aktuelles Gerät nachweisbar bietet. Das Backend erzwingt sie auch für interne Aufrufpfade. Abfragen sind getrennt von Befehlen. Erneute Dateiübertragung verwendet denselben bestätigbaren Versuchspfad nur vor Beginn des Startfensters. Die Verbindung ist pro Gerät begrenzt und beeinflusst andere Drucker nicht. Polling verwendet keine schreibenden Protokolloperationen.

## API und UI

| Vorhandene Oberfläche | Erweiterung und Kompatibilität |
| --- | --- |
| Drucker anlegen, bearbeiten, lesende Verbindungsprobe | Erweiterte Schemas für Provider, Ziel, unveränderliche Geräteidentität und Freigabe. Eingabegeheimnisse getrennt zur Konfiguration. Rückgaben enthalten nur konfiguriert/nicht konfiguriert. Provider-Freigabe verlangt die bestehende Instanz-Administration. Einrichten und Bearbeiten verwenden die vorhandenen Druckerrechte. Die explizite Dispatch-Freigabe verlangt Instanz-Administration. Eine manuelle Dateifreigabe verlangt Drucker-Änderungsrecht und den jeweiligen Datei- und Auftragszugriff. |
| Status und Geräteliste | Additive Provider-, Beta-/Freigabe- und Fähigkeitsfelder sowie Frische. Druckerliste und Einzelstatus behalten objektbezogenen Scope. Unbekannte Werte werden als unbekannt ausgewiesen. |
| Druckersteuerung | Vorhandene Pause/Fortsetzen/Abbruch-Aktionen gehen für Beta-Geräte über den Provider-Vertrag. Nicht verfügbare Operationen werden als unzulässig erklärt. Fehler bleiben beim gewählten Provider. |
| Bibliotheksupload | `.gcode` über einen klar gekennzeichneten Beta-Pfad. Keine neue allgemeine Rohdatei-Zulassung in Archiv/Kalkulation. Server prüft Bytes, Limits und Eigentum. |
| Queue erstellen, ändern, starten und erneut drucken | Vorhandene Queue-/Archiv-/Dateirechte und gezielte Gerätebindung gelten auch bei API-Nutzung. Sammelaktionen und alternative Auftragswege durchlaufen dieselben zentralen Prüfungen. Pfade ohne gemeinsamen Schutz sperren Beta-Ziele. |
| Queue- und Laufanzeige | Additive Information zur Auftragsprüfung, ausstehendem Start und ungeklärter Zuordnung. Anzeige eines Fremddrucks als getrennte Gerätebeobachtung. |
| Bestehende externe Kamera | Bereits unterstützte externe Kameraquelle kann separat eingerichtet werden. Sie hat eigene Zugangs- und Zielprüfung. Gerätezugänge werden nicht an einen Kamera-Ursprung weitergereicht. |

Neue Antwortfelder bleiben optional oder haben sinnvolle Bambu-Defaults für bestehende Clients. Die etablierten HTTP-Konventionen der jeweiligen Route bleiben maßgeblich. Fehlerfälle differenzieren unzulässigen Scope, unzulässigen Gerätezustand, ungeeignete Datei, Providerfehler und unbekanntes Ergebnis. Nur berechtigte Nutzer sehen Details, die auf Gerät, Auftrag oder Standort schließen lassen.

### API der Moonraker-Lesevorschau

- `GET /printers/scope-options` listet Namen und gemeinsame IDs im zugewiesenen Gerätebereich für Benutzer und API-Schlüssel mit Drucker-Leserecht.
- `GET /printer-previews` und `GET /printer-previews/{printer_id}/status` verwenden dieselbe ID und dasselbe Drucker-Leserecht. Ein fremdes Gerät liefert 404. Zieladresse und Information zum hinterlegten Schlüssel sind Verwaltungsdaten.
- `GET /bulk/printer-overview?ids=…` liefert die angeforderten, zulässigen Bambu-Zustände und bei aktiver Beta die zulässigen Moonraker-Zustände in einer Antwort. `moonraker_enabled` spiegelt die Live-Freigabe für authentifizierte Aufrufer. Eine leere `ids`-Liste erlaubt eine reine Moonraker-Übersicht. Die Route prüft den API-Schlüssel einmal. Gerätefremde Einträge fehlen, Zieladresse und Schlüsselinformation bleiben der angemeldeten Administration vorbehalten.
- Aufnahme, Probe und Änderung erfordern eine angemeldete Instanz-Administration. Änderung und Löschung prüfen den Gerätebereich.
- `PUT /settings/moonraker-beta` setzt `enabled` mit angemeldeter Instanz-Administration und Recht zur Änderung der Einstellungen. Bei Deaktivierung stoppt der Vorschau-Monitor laufende Abfragen und Proben.

Beim Anlegen und Bearbeiten kann eine Instanz-Administration unter `camera` eine lokale HTTP(S)-URL und den Typ `snapshot` oder `mjpeg` dem Gerät zuordnen. In `PATCH` bedeutet `camera: null` entfernen. Ein ausgelassenes Feld erhält die Quelle. Status und Übersicht liefern `has_camera`. Die Kameraadresse ist ein Verwaltungsfeld.

`GET /printer-previews/{printer_id}/camera/snapshot` benötigt `camera:view`, Druckerzuweisung und aktive Beta. Die Antwort enthält ein JPEG für die angeforderte gemeinsame Drucker-ID. PrintOps prüft und bindet das Kamera-Netzwerkziel für jeden Abruf. Kameraaufrufe übernehmen keine Moonraker-Zugangsdaten. Das Abschalten beendet laufende Bildabrufe. Die native Kameraprüfung am Gerät ist im [WP2-Prüfablauf](../wp2-acceptance.md#kamera) beschrieben.

## Netzwerk-, Datei- und Berechtigungsgrenzen

- Die Anwendung akzeptiert ausschließlich administrativ vorgesehene lokale HTTP(S)-Ziele, einschließlich dokumentierter lokaler Reverse-Proxys, mit geprüfter Host-/Portbindung. Keine URL-Anmeldedaten, Fremd-Ursprünge, Redirects, impliziten Proxys oder wechselnden Zieladressen mit demselben Credential. Zertifikatsprüfung bei HTTPS bleibt aktiv. Spezialadressen und lokale Dienste der App bleiben gesperrt. DNS-Auflösung und tatsächliche Verbindung werden im selben Regelwerk geprüft.
- Feste Adapter-Routen setzen validierte Pfadsegmente ein. Provider-Dateinamen und Metadaten werden als externe Eingaben behandelt. Lokale Ablage verwendet `safe_join_under`. Dateigröße, abgeleitete Metadaten, Pfadtiefe und Ressourcenbudgets bleiben begrenzt.
- Vorhandene API-Key-Scopes, Rollen, tatsächliche Druckerbereiche, Eigentum und Zugriff auf Archiv und Bibliothek werden einzeln geprüft. Die Entwicklung prüft auch den vorhandenen optionalen Authentifizierungsmodus. Ist die App-Authentifizierung aus, werden Beta-Einrichtung, neue Proben, Uploads und Gerätebefehle gesperrt. Ein vorhandener Versuch bleibt abgleichbar. Bedienung am Gerät ist weiterhin möglich. Gerätescope-Fehler folgen der bestehenden 404-Semantik, wenn das Objekt verborgen werden muss.
- Beta aus bedeutet keine neuen Proben, Uploads oder Starts. Nur Hintergrundbeobachtung und vorhandene berechtigte Pause/Abbruch-Aktionen für vorher begonnene und eindeutig zugeordnete Versuche bleiben möglich. Der Status des unsicheren Versuchs wird weiter ermittelt. Es gibt keinen automatischen Pause-/Abbruchbefehl beim Umschalten.
- Ops-Diagnose erfasst Provider, Vorgang, lokale Versuch-ID, Dauer, Retry-Klasse und sicheren Fehlercode. Externe IDs werden bei Supportexport gemäß vorhandenen Datenschutzregeln behandelt. Tokens, Passwörter, Rohantworten und Kundendateinamen bleiben aus Diagnose und Release-Nachweisen.

## Anforderungen an die Laufidentität

Bei globalen Gerätebefehlen verhindert der Adapter konkurrierende PrintOps-Aktionen pro Gerät. Ohne controllerseitigen Jobvergleich ist ein nativer Parallelbefehl zwischen Prüfung und Versand technisch möglich. Der Testbetrieb verwendet pro Gerät eine steuernde Stelle. Bei erkennbarer Fremdsteuerung bleibt der PrintOps-Befehl gesperrt.

Der Scheduler akzeptiert die exakte kanonische Datei relativ zum vorgesehenen Gerätespeicher. Zweifelsfreie Zugehörigkeit braucht zusätzlich eine frische Generation und einen plausiblen Zeit-/Verbindungsbezug, je nach API eine native Job-ID oder einen gleichwertig belegten Zusammenhang. Bei wiederholten Dateinamen oder einem zweiten Print zählt die konkrete Bindung zum Versuch. Eine alte History-Zeile, eine ähnliche Datei, Idle, bloßer Fortschritt, fehlende Antwort und ein Übergang nach Offline reichen nicht als Endnachweis.

Ein terminaler Status schreibt höchstens einen erfolgreichen oder fehlgeschlagenen Lauf. Material- und Qualitätsbuchung bleiben an die vorhandene fachliche Freigabe und deduplizierte Run-Identität gebunden. Externe Gerätejobs erscheinen nur als Gerätebeobachtung. Die Bedienhandlung zur manuellen Klärung wird protokolliert und erzeugt ohne eigenen belastbaren Endbeleg keinen Erfolg.

[Zustände und Speicherung](../data-model.md) · [Prüfszenarien](../quickstart.md)


## Umgesetzte Beta-Routen für Rohdateien

| Route | Vertrag |
| --- | --- |
| `POST /library/files?beta_raw_gcode=true` | Aktive Beta, benanntes Konto und Upload-Recht. Verwaltete Einzeldatei in Textform bis 64 MiB mit SHA-256. |
| `PUT /printer-previews/{printer_id}/gcode-profile` | Administrativer und gerätebezogener Zugriff. Profilname, Modell und Düsendurchmesser erzeugen einen an die Verbindung gebundenen Profilstand. Eine Profil- oder Verbindungsänderung widerruft die Schreibfreigabe. |
| `PUT /printer-previews/{printer_id}/gcode-profile/approval` | Aktives Administrationskonto mit Zugriff auf das Gerät. `profile_sha256` bindet `approved` an den exakten, gespeicherten Profilstand. Eine erteilte Freigabe setzt den eingeschalteten Betaschalter voraus. Widerruf ist auch bei ausgeschaltetem Schalter möglich. Fehlender oder veralteter Profilstand führt zu `409`. |
| `POST /queue/raw-gcode` | Genau eine Bibliotheks- oder Archivdatei, Quell- und Profil-Digest, Drucker-ID, Material und Plattenbestätigung. Fehlende Angaben benötigen ein Drucker-Änderungsrecht. |
| `POST /printers/{printer_id}/beta-jobs/{queue_id}/start` | Erfordert die Freigabe des exakten Profilstands sowie Geräte-, Datei- und Auftragsrechte. `202` bezeichnet einen angenommenen Versuch. |
| `POST /printers/{printer_id}/beta-jobs/{queue_id}/controls/{action}` | Pause und Abbruch benötigen einen beobachteten Versuch, eine passende Gerätebindung und einen frischen, exakt passenden Gerätejob; Fortsetzen verlangt zusätzlich die aktive Profilfreigabe. Ein Widerruf nimmt die Notbremse nicht weg. |
| `POST /printers/{printer_id}/beta-jobs/{queue_id}/resolve` | Ein berechtigter Administrator schließt einen unklaren Versuch mit frischer Leerlaufbeobachtung und Begründung. Es entsteht kein positiver Lauf. |

Die Queue ergänzt je Rohdatei den Versuchszustand und die aktuelle Anzeige der Startfreigabe. Die eigentliche Startentscheidung prüft Rechte, Beta-Schalter, Profil und Datei erneut. Ein Widerruf beendet die Freigabe neuer Schreibbefehle, erhält den Abgleich bereits gesendeter Versuche und verhindert den Start von Reservierungen aus der vorherigen Freigabe. Der Vollrestore verlangt für neue Starts eine erneute Profilfreigabe, während der Abgleich der bereits gesendeten Versuche weiterläuft. Eine Geräteabnahme findet für diese Beta nicht statt.

### PrusaLink · Lesevorschau und Queue

`PUT /settings/prusalink-beta` steuert den Provider unabhängig. `/printer-previews/configuration?provider=prusalink` und `/printer-previews/?provider=prusalink` liefern die zugehörige Freigabe und den geschützten Gerätescope. Die gemeinsame Druckerübersicht liefert zusätzlich `prusalink_enabled` und `prusalink`. Mit `provider=all` kann die Dateibibliothek die Schalter und verfügbaren Vorschauziele beider Provider gemeinsam abfragen.

Ein aktiver Auftrag hat übereinstimmende IDs aus Status und Jobdetail. Ein fehlender oder gewechselter Job beendet diese Zuordnung. Der schreibbare Speicher wird vor der Übertragung frisch geprüft. Der erfolgreiche Upload bestätigt nur die Annahme der Datei ohne Autostart. Der Startpfad für USB bindet die Zielbytes über Größe und SHA-256 an Lang- und FAT-Kurznamen. Der Kurzname ist Bestandteil des vor dem Start zu speichernden Versuchs. Ein immer noch sichtbares Jobdetail kann den Terminalzustand belegen, wenn die vorher aktiv beobachtete Job-ID, beide Dateinamen und USB-Speicher exakt übereinstimmen. Ein leerer Job nach Verbindungsverlust bleibt zur Klärung. Die Lesevorschau und das Vormerken von Dateien erfordern den App-Schalter. Ein physischer Gerätestart braucht zusätzlich die Schreibfreigabe für den konkreten Profilstand.

### OctoPrint · Dateipfad und Abschluss

Der Adapter nutzt die Kompatibilitäts-API `0.1`. Ein lokaler Druckversuch bindet an die logische Drucker-ID, an den fest konfigurierten Host sowie an Herkunft `local` und vollständigen relativen Dateipfad. Der Adapter überträgt ausschließlich den generierten Versuchsdateinamen an den Host, ohne Autostart und mit der serverseitigen Option gegen Überschreiben. Der Start erfolgt über die genaue Datei mit vorausgehender Byteprüfung. Die Jobbefehle setzen eine frische Beobachtung von Herkunft und Pfad voraus. Der geräteweite Endpunkt unterstützt keine atomare Jobbedingung. Bei wechselnden Jobs zwischen Beobachtung und Befehl muss die Freigabe der Bedienbefehle gesondert geprüft werden.

Ein Terminalereignis liefert Herkunft, Pfad und ein ausdrückliches Ergebnis. Es braucht einen authentifizierten Ursprung und eine zeitliche Zuordnung zu einem persistierten Versuch. Sollte das Ereignis fehlen, liefert Dateihistorie nur dann einen positiven Beleg, wenn die exakte lokale Versuchsdatei genau einen Erfolg, keine Fehler und den letzten positiven Endzeitpunkt im gespeicherten Fenster ausweist. Bei abweichendem oder fehlendem Beleg bleibt die Zuordnung offen. Die gemeinsame Warteschlange nutzt den REST-Nachweis auch nach einem Neustart. Der Ereignisleser verwendet eine authentifizierte, an den Host gebundene Verbindung und verarbeitet nur Ereignisse bereits beobachteter Versuche. Die Lesevorschau lässt sich separat aktivieren. Gerätestart bleibt bis zur Profilfreigabe gesperrt.
