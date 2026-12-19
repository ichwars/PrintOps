# Datenmodell und Zustände

Der Entwurf ist additiv. Vorhandene Identifikatoren, Besitzer, Projekt-/Auftragsreferenzen, Archivbeziehungen und Bambu-Zugangsdaten behalten ihre Bedeutung.

## Drucker und Verbindung

| Information | Speicherung und Regel |
| --- | --- |
| Schnittstelle | Stabiler Typ `bambu`, `moonraker`, `prusalink` oder `octoprint`. Backend- und DB-Default für Altbestand ist `bambu`. Ein vorhandenes Gerät wird nicht im selben Datensatz in einen anderen Provider umgewandelt. |
| Geräteidentität | Bestehende PrintOps-Drucker-ID für alle Referenzen. Bambu-Seriennummer bleibt unverändert. Externe Identität wird separat mit Provider und Ursprung geführt. Wo das Protokoll keine verlässliche Seriennummer liefert, nutzt PrintOps eine stabile interne Kennung mit eindeutig validiertem Provider/Ziel. |
| Verbindung | Dokumentiertes lokales Ziel mit Scheme, Host, Port und gegebenenfalls Basis-Pfad. Zugang separat, schreibbar für berechtigte Verwaltung, verschlüsselt gespeichert mit bestehendem geeignetem Secret-Mechanismus. Wenn kein passendes Projektmuster existiert, wird dessen Integration in WP1 als eigenes Arbeitsergebnis dokumentiert. |
| Profil und Freigabe | Modell, Geräte-/Firmware-/API-Nachweis und Zielprofil. Lesemodus oder Dispatch-Freigabe. Eine Änderung von Ziel, Credential oder Geräteprofil sperrt den Dispatch bis zur neuen Probe und Freigabe. Aktive oder ungeklärte Versuche sperren Zieländerung und Löschung. |
| Fähigkeiten und Verbindungsgeneration | Gültige Beobachtungen mit Zeit, Herkunft und Generation. Hardwarefähigkeit und Freigabe sind getrennte Kriterien. Veraltete Werte bleiben Anzeige-Information, aktuelle Befehle erfordern frische Evidenz. |

Migrations- und Restoretests prüfen neue und alte Schemata auf SQLite und PostgreSQL. Beta-Schreibfreigaben werden nach Restore erneut bewusst aktiviert. Vollsicherungen mit verschlüsselten Geräteeinstellungen brauchen den zugehörigen Schlüssel oder eine dokumentierte Neueingabe. Git-, Diagnose- und normale API-Exporte enthalten keine Gerätezugänge.

## Persistenz der Moonraker-Lesevorschau

`printers.id` ist die gemeinsame Geräte-ID für Bambu und Moonraker. `printers.provider` ist für vorhandene Zeilen standardmäßig `bambu`. Die Vorschautabelle speichert das geprüfte Verbindungsziel und das verschlüsselte Credential. `printer_previews.printer_id` verknüpft jede Vorschau eindeutig mit der gemeinsamen Geräte-ID. Die ursprüngliche Vorschau-ID bleibt nur ein interner Schlüssel. Die idempotente Startmigration trägt fehlende Verknüpfungen nach. Benutzer- und API-Key-Zuweisungen verwenden dieselben gemeinsamen IDs.

Die Instanzeinstellung `moonraker_beta_enabled` liegt in `settings`. Ohne gespeicherten Wert und nach einer Vollwiederherstellung gilt `false`.

## Datei und Zielkompatibilität

| Information | Speicherung und Regel |
| --- | --- |
| Geprüfte Datei | Referenzen auf Bibliothek oder Archiv, Dateityp, tatsächlicher Umfang, Hash und gespeicherter sicherer Pfad. Rohdaten folgen dem bestehenden Datei- und Aufbewahrungsmodell. |
| Zielnachweis | Profilkennung und Inhaltsfassung, verwendbare Slicer-Metadaten, Anzahl erwarteter Werkzeuge, Düse und nachgewiesene Maschinenkompatibilität. Bei fehlenden Metadaten kann ein Berechtigter die Eignung nach dokumentierter Prüfung für genau diese Kombination bestätigen. |
| Material | Tatsächlicher Messwert, Schätzung aus Datei oder unbekannt. Das jeweils vorhandene Material- und Qualitätsmodell entscheidet über fachliche Buchungen. |
| Wiederholungsdruck | Neue Queue-ID und neuer Versuch. Ursprüngliches Quellartefakt bleibt im Archiv. Änderung von Inhalt oder Ziel macht eine alte Eignungsbestätigung ungültig. |

## Dispatch-Versuch, Gerätejob und Drucklauf

Fremdprovider-Versuche liegen additiv in `provider_dispatch_attempts`. Teilindizes erlauben je eine aktive Bindung pro Geräte-ID und pro Queue-ID in SQLite und PostgreSQL. Die Queue behält ihre vorhandenen Statuswerte. Ein bestätigter Drucklog-Eintrag erhält die Versuch-ID als eindeutigen Schlüssel. Die ursprüngliche Rohdatei bleibt über die Archiv-ID und den SHA-256-Digest identifizierbar.

- Versuch-ID, Queue-ID, Drucker-ID, Provider, feste Quellreferenz und Hash, eindeutiger kanonischer Remotepfad, Besitzer und Zeitpunkte.
- Bei PrusaLink wird der verifizierte FAT-Kurzname in `remote_file_alias` gemeinsam mit dem Startfenster eingetragen. Der generierte Langname bleibt `remote_path`. `external_job_id` erhält die ID erst nach einer aktiven, exakt passenden Gerätebeobachtung. Alte Versuche erhalten einen leeren Alias.
- `approval_revoked` markiert aktive Versuche, deren gebundene Profilfreigabe entzogen wurde. Reservierte oder hochgeladene Versuche können danach kein Startfenster mehr öffnen. Bereits versandte Versuche werden über denselben Profilstand und dieselbe Geräteidentität weiter abgeglichen. Der Vollrestore setzt diese Abgleicherlaubnis zurück und lässt vor dem Start widerrufene Versuche gesperrt.
- Beginn des Befehlsfensters vor der Geräteanfrage, getrennte Empfangs- und beobachtete Startdaten, belegte externe Job-ID falls verfügbar, Beobachtungs-/Verbindungsgeneration.
- Maximale eine aktive oder ungeklärte Bindung je Gerät. Eindeutigkeit und atomare Aufnahme müssen in beiden Datenbanken wirken. Abbruch vor dem Senden und Wiederanlauf eines alten Anspruchs werden über kurze Transaktionen serialisiert.
- Drucklauf und Archiv verknüpfen die eindeutige Queue-/Versuch-ID. Bestehende Sperren für Run, Material- und Qualitätsbuchung werden wiederverwendet. Wiederholte Events, Polling oder Neustart erfordern idempotente Fortschreibung. Abschlussdaten und Sperren bleiben bei deaktivierter Beta erhalten.

| Versuchszustand | Übergänge und Evidenz |
| --- | --- |
| Beansprucht / Datei wird übertragen | Erlaubt nur nach atomarem Claim und gültigem Ziel. Fehler hier kann die Warteschlange bei sicher ausgeschlossener Startaktion kontrolliert freigeben. |
| Datei bestätigt / Start wird angefragt | Letzte Freigaben prüfen, dauerhaft speichern, anschließend einmal senden. Abbruch vor dem Punkt verhindert Versand. |
| Start ausstehend oder unklar | Acknowledgement oder fehlende Antwort, aber noch keine positive Beobachtung. Sperre je Gerät. App-Neustart rekonstruiert aus dem persistierten Versuch. |
| Läuft / pausiert | Frische positive Übereinstimmung von Gerät, Versuchspfad und beobachtetem Job. Pause/Resume/Abbruch werden pro Job behandelt. |
| Abgeschlossen / fehlgeschlagen / abgebrochen | Positiv passend zugeordneter Endbeleg. Bei fehlenden Daten bleibt der Zustand zur Prüfung. Maschinenabschluss und Qualitätsentscheidung werden getrennt fortgeschrieben. |
| Belegt nicht gestartet | Eindeutige Ablehnung oder anderer belastbarer Gegenbeleg. Neue Startentscheidung erfordert aktuelle Freigaben und einen neuen Versuch. |
| Manuell geklärt | Berechtigter Bediener hält Begründung und beobachteten Gerätezustand fest. Ohne belegtes positives Ende bleibt der Abschluss ohne Erfolgs- oder Materialbuchung. |

Öffentliche Queue-Statuswerte bleiben kompatibel. Ein additives Feld stellt den Fortschritt der Startbestätigung und den Sperrgrund dar. Bestehende Queries oder Automationen lesen ihre bisherigen Statuswerte weiter. Neue UI-Karten verwenden beide Informationen bei Beta-Geräten.

## Abnahmenachweis

Dokumentation erfasst Druckermodell, Firmware, gegebenenfalls Host- und API-Version, Verbindungsweg, Slicer und Profil, freigegebene Fähigkeiten, Datum und anonymisierten Ergebnisbeleg. Betreiberzuordnung und rohe Gerätedaten bleiben intern.
