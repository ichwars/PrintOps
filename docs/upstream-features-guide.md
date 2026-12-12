# Neue Druck-, Lager- und Dateifunktionen bedienen

Diese Anleitung beschreibt die wichtigsten Bedienänderungen aus dem
[Upstream-Abgleich](upstream-implementation-2026-10-11.md). Bestehende Aufträge,
Reservierungen, Beschaffungsregeln und Kalkulationen bleiben maßgeblich.

## Eingebettete Slicer-Profile und Plattentemperatur prüfen

Scheitert der Slicer mit den ausgewählten Profilen, verwendet PrintOps für
einen automatischen zweiten Versuch die eingebetteten Einstellungen nur
bei eindeutig passendem Druckermodell. Die Fehlermeldung des Slicers zeigt,
wenn der ausgewählte Auftrag nicht verarbeitet werden kann.

Bei einem Mehrplattenprojekt liest PrintOps den Plattentyp der ausgewählten
Platte aus der 3MF. Für das Vorheizen nutzt es die passende Temperatur der
tatsächlich verwendeten Filamente. Bei fehlenden eindeutigen Angaben bleibt
der aus der 3MF abgeleitete Sollwert offen.

## Qualität eines abgeschlossenen Drucklaufs bestätigen

Nach einem abgeschlossenen Druck kann PrintOps eine Qualitätsbestätigung
anfordern. Öffne den Hinweis oder den Druckverlauf des betreffenden Archivs und
bewerte den konkreten Drucklauf. Erfasse die Gut- und Ausschussmenge im Dialog.
Ein bereits gestarteter Folgedruck verdrängt die Bewertung des vorherigen
Laufs nicht. Historische Abfragen aus einer Benachrichtigung öffnen die
angemeldete Oberfläche; öffentliche Aktionslinks sind an den passenden aktuellen
Lauf gebunden.

Die Qualitätsmengen beziehen sich auf Teile. Eigene Batch-Ziele und
Nachproduktion zählen weiterhin Druckläufe. Eine Qualitätsbestätigung führt
keine automatische Lager-, Auftragslieferungs- oder Versandbuchung aus.
Diese Schritte bleiben im bestehenden Auftrags- und Lagerablauf.

## Gefilterte Warteschlange umsortieren

Ziehe einen sichtbaren Auftrag an seine gewünschte Stelle oder verwende die
Sortieraktion auf dem Mobilgerät. Bei einem Standort-, Besitzer- oder
Druckerfilter werden die sichtbaren Aufträge in ihren bisherigen Plätzen der
gesamten Warteschlange neu geordnet. Ausgeblendete Aufträge behalten ihren
Platz. Bereits zum Druckstart übernommene Aufträge lassen sich dabei nicht
mehr verschieben. Druckerrechte und die eigenen Batch-Zuordnungen bleiben
wirksam.

## Druckbatch abbrechen

Nutze die Abbruchaktion des Batches oder `DELETE /api/v1/queue/batches/{id}`.
Der Batch und seine wartenden Druckjobs werden gemeinsam als abgebrochen
gespeichert. Bereits gestartete Drucke laufen weiter. Bei älteren
abgebrochenen Batches mit verbliebenen wartenden Jobs lässt der Scheduler
diese Jobs aus. Ein erneuter Abbruch räumt die wartenden Einträge auf.

Das Feld `status` in der Batch-Antwort ist schreibgeschützt. Eine
`PATCH`-Anfrage mit `status` wird mit HTTP 400 abgelehnt. Andere Angaben
derselben Anfrage werden dabei ebenfalls verworfen.

## Düsengröße bei automatischer Druckerwahl

Bei modellbezogenen Aufträgen berücksichtigt PrintOps den Düsendurchmesser
aus der 3MF-Datei. Ein Drucker mit nachweislich unpassender Düsengröße wird
übersprungen. Ohne vollständige Düseninformationen bleibt der Drucker
wählbar. Bei ausgeschalteten Druckern beeinflussen zuletzt gemeldete
Düsendaten die Einschaltreihenfolge. Nach dem Aufwecken gelten die aktuellen
Daten. Gibt es keine passende Düse, nennt die Warteschlange die benötigte
Größe.

## Warteschlangenverlauf durchsuchen und leeren

Öffne in der Warteschlange den Reiter **Verlauf**. Drucker, Standort und Status
grenzen die Ergebnisse ein. **Mehr laden** ruft weitere Einträge ab.
Zusammengehörige Einträge eines Auftrags erscheinen in derselben Gruppe.

**Verlauf leeren** übernimmt die aktuellen Filter. PrintOps löscht nur passende
Einträge, für die dein Konto Lese- und Löschrechte hat. Ein Eintrag, den PrintOps
als Quelle zum erneuten Anlegen einer Auftragsgruppe braucht, bleibt erhalten.

## Material-Wartemeldungen auswerten

Aktiviere im gewünschten Benachrichtigungskanal **Auftrag wartet**.
Bei zu wenig Filament nennt PrintOps den Drucker, das Material, den Slot und die
benötigte Menge. Ist die Restmenge bekannt, steht sie ebenfalls in der Meldung.
Bei einem generischen Webhook enthält `waiting_reason` weiterhin den Code
`filament_short`. Der lesbare Grund steht in `waiting_detail`.

## Projektfälligkeit verwenden

Wähle im Projektformular den Fälligkeitstag. Die Projektübersicht und die
Detailansicht öffnen das Formular mit dem gespeicherten Kalendertag.
Die Detailansicht zeigt denselben Tag in jeder Zeitzone an. Der Hinweis zur
Fälligkeit zählt die Kalendertage ab dem heutigen Tag im Browser.

## Wiederholte Drucke im Projektverlauf sehen

Öffne das Projekt und scrolle zum Aktivitätsverlauf. Abgeschlossene und
fehlgeschlagene Druckläufe einer Datei erscheinen dort als einzelne Einträge
mit ihrer Abschlusszeit. Der Verlauf zeigt die Druckläufe, die du gemäß
den Archiv- und Druckerrechten sehen darfst. Ältere Archive ohne separate
Drucklaufhistorie behalten ihren bisherigen Eintrag.

## MQTT-Energie über Mitternacht zuordnen

Öffne die MQTT-Steckdose und trage im Bereich **Energie** den JSON-Pfad des
Gesamtzählers ein. Die Tagesenergie kann aus demselben Topic kommen. Fehlt
ein eigenes Energie-Topic, liest PrintOps den Gesamtzähler aus dem
Leistungs-Topic. Gib mit dem Multiplikator die Umrechnung in kWh an.

Der Gesamtzähler liefert Anfangs- und Endwert für den Drucklauf. Eine
frische Zählermeldung kann nach dem Neustart mit dem gespeicherten Startwert
verglichen werden. Liegt der Endwert nach einem Zählerreset unter dem
Startwert oder ändert sich die Messkonfiguration während des Drucks, bleibt
der Verbrauch dieses Drucklaufs offen. Ohne konfigurierten Gesamtzähler nutzt
die bisherige Laufbuchung den Tageszähler.
Für den Druckabschluss wartet PrintOps im Hintergrund bis zu 60 Sekunden auf
eine neue Gesamtzählermeldung. Bei fehlender Messung oder einem bereits
gestarteten Folgedruck bleibt der Verbrauch des abgeschlossenen Laufs offen.


## Statistiken für einen Zeitraum exportieren

Wähle im Dashboard den Zeitraum aus und öffne **Statistiken exportieren**.
CSV, Excel und die Fehleranalyse übernehmen dieselbe Auswahl und gegebenenfalls
den gewählten Benutzerfilter. Ein Anfangs- oder Enddatum gilt einschließlich
des ganzen Tages in der Zeitzone des Browsers.

**Gesamt** bezieht alle passenden Druckläufe in die Kennzahlen ein.
Die wöchentliche Aufschlüsselung in den Exporten zeigt bis zu 104 Wochen am Ende
des gewählten Zeitraums.

## Materialnummern und Bestandswarnungen

In der Filamentübersicht lassen sich Spulen nach Materialidentität gruppieren.
Die Materialnummer gehört zur Kombination aus Material, Untertyp, Marke und
Farbe. Mehrere Spulen derselben Kombination teilen diese Nummer. Bereits
vorhandene Beschaffungsangebote und Einstellungen bleiben erhalten, auch wenn
ältere Einträge leere Werte unterschiedlich gespeichert haben.

Bearbeite die Materialnummer über die Bestandsübersicht. Die Änderung behält
Vorlaufzeit, Sicherheitsmarge und den Ruhemodus der Beschaffungsregel bei.
Filament, Kleinteile und Lagerartikel verwenden den gemeinsamen Nummernkreis;
manuell vergebene Nummern können deshalb nicht parallel für einen anderen
Artikel beansprucht werden. Das Anzeigen oder Drucken eines Etiketts vergibt
keine neue Materialnummer.

Bestellpunkt-, Stock-Break- und Low-Filament-Ereignisse verwenden die vorhandenen
Bestands-, Reservierungs- und Forecast-Daten. Aktiviere die gewünschten
Ereignisse bei deinem Benachrichtigungsanbieter. Ruhezeiten und Digest bleiben
wirksam. Bei einer fehlgeschlagenen Zustellung wiederholt PrintOps nur die noch
offenen Anbieter. Anbieter mit bereits erfolgreicher Zustellung erhalten
dieselbe Warnung nicht erneut.

Low-Filament-Warnungen behalten erfolgreiche Zustellungen und bereits
angelegte Digest-Einträge auch nach einem Neustart. Eine vorübergehend
deaktivierte Benachrichtigung oder ein ausgefilterter Drucker löscht diese
Historie nicht. Sobald PrintOps eine Erholung des Füllstands oder einen
Spulenwechsel beobachtet, kann eine neue Low-Filament-Warnung entstehen.

Beim ersten Lauf nach dem Upgrade kann eine ältere Bestandswarnung einmalig
erneut erscheinen: Alte globale Warnungseinträge enthalten keinen Nachweis
einer erfolgreichen Zustellung pro Anbieter.

Im Spoolman-Modus stammen Netto-, Tara- und Anfangsgewicht sowie Produktlinie
weiterhin aus Spoolman. Das Zurücksetzen des Verbrauchszählers setzt die
Verbrauchsbasis zurück und verändert das tatsächliche Spulengewicht nicht.

## Presets, Farben und Leerspulen bei der Anlage auswählen

Bei einer neuen eigenen Spule ergänzt ein Slicer-Preset freie Angaben zu Marke,
Material und Subtyp. Manuelle Angaben bleiben erhalten. Wählst du beispielsweise
**PLA Matte** und das dazu passende Preset, führt PrintOps **PLA** als Material
und **Matte** als Subtyp.

Die Farbauswahl zeigt passende Katalogfarben zuerst. Über **Alle**
kannst du weitere Farben derselben Katalogmarke einblenden und durchsuchen.
Bei der Leergewichtsauswahl stehen passende Markeneinträge am Anfang. Bereits
gewählte Leerspulen und die Suche nach Name oder Gewicht bleiben verfügbar.

## Etiketten vorbereiten und exportieren

Wähle die Spulen oder Kleinteile aus und öffne den Etikettendialog. Wähle eine
Vorlage und die gewünschten Datenfelder; die Vorschau aktualisiert sich mit
der Auswahl. Die verfügbaren Felder umfassen unter anderem Materialnummer,
Gewicht, Temperatur, Lagerort und Notiz. Deine Auswahl bleibt lokal gespeichert.

PDF eignet sich für den bisherigen Druckablauf. PNG exportiert einzelne
Etiketten; mehrere Bilder werden gemeinsam als ZIP heruntergeladen. Für PNG
stehen 203, 300 und 600 dpi zur Verfügung. Der Schwarzweißmodus unterstützt
Thermodrucker. Bei Avery-Bögen kannst du die Startposition auf einem bereits
teilweise verwendeten Blatt wählen.

## Dateien, externe Links und Fotos

In der Dateiverwaltung kannst du bei einer Library-Datei einen externen Link
und eigene Ergebnisfotos ergänzen. Die Links öffnen externe Projektseiten;
die Datei bleibt im bisherigen Projekt- und Besitzerkontext. Löschen oder
Bearbeiten setzt weiterhin die jeweiligen Datei- und Projektberechtigungen
voraus.

Für unterstützte Bild-, PDF- und Tabellendateien öffnet die Vorschau den Inhalt
direkt im Browser. Zoome bei Bedarf oder wechsle in den Vollbildmodus.
PDF-Vorschauen zeigen mehrere Seiten; Tabellenvorschauen unterstützen die
freigegebenen Tabellenformate. STEP-Dateien werden in einer eigenen
3D-Vorschau verarbeitet. Sehr große oder zu komplexe Dateien können die
Vorschaugrenzen überschreiten und werden dann mit einer Fehlermeldung beendet.

Wähle mehrere STL-Quelldateien und öffne die Kombinieren-Aktion. Im Dialog
kannst du Kopien festlegen; die Objekte werden in einer gemeinsamen 3MF-Datei
positioniert. Die neu erzeugte Datei ergänzt die Library; die
Quellen bleiben erhalten. Prüfe die Platte anschließend im Slicer, bevor du
sie für einen Druck einplanst.

Desktop-Slicer können unterstützte Quelldateien über einen kurz gültigen Link
mehrfach abrufen. Ein solcher Link gibt nur die ausgewählte Ressource frei.
Nach dem Löschen einer Library-Datei ist sie auch mit einem zuvor ausgestellten
Slicer-Link nicht mehr abrufbar.

## Druckverlauf und Benachrichtigungen

Im Druckverlauf kannst du Kosten- und Energiespalten ein- oder ausblenden und
die unterstützten Spalten sortieren. Kosten verwenden weiterhin die eigene
Währung und Kalkulationsgrundlage. Mengen und Qualitätsdaten bleiben dem
jeweiligen Drucklauf zugeordnet.

Bei Benachrichtigungen lässt sich die Fotoübertragung je Anbieter aktivieren.
Deaktivierte Fotoübertragung entfernt auch Fotoverweise aus Textvariablen.
Fotos geben keine allgemeinen Kamera- oder Dateirechte frei. Die vorhandenen
Kamera- und Benutzerberechtigungen gelten weiter.

Fortschrittsmeldungen beginnen erst mit der ersten tatsächlichen Druckschicht.
Vorheizen und vorbereitende Schritte zählen nicht als Druckfortschritt.
ntfy-Ereignisse verwenden die konfigurierte Ereignispriorität.

## Restzeit und geplante Druckpausen

Wähle in den Anzeigeeinstellungen für den Browser-Tab zwischen
Druckfortschritt und verbleibender Druckzeit. Sobald eine Restzeit vorliegt,
zeigt der Browser-Tab sie bei laufendem Druck an.

Die Druckerkarte zeigt die nächste geplante Pause aus der aktiven 3MF-Platte.
Bei Standardgeschwindigkeit berechnet PrintOps die ungefähre Zeit bis zur
Pause aus der Restzeit des Druckers und den Zeitmarken des Slicers. Bei
abweichender Geschwindigkeit oder fehlender Zeitangabe zeigt die Karte die
Schicht. Die Vorschau setzt voraus, dass PrintOps die 3MF-Platte dem aktiven
Drucklauf zuordnen kann.

Unter **Einstellungen → Integrationen → Benachrichtigungen** lässt sich die
Vorwarnung je Anbieter einschalten. Der Vorlauf ist zwischen einer und
120 Minuten einstellbar, standardmäßig sind es fünf Minuten. PrintOps
speichert pro Drucklauf die zuletzt gemeldete Schicht. Eine nach Neustart
weiterlaufende Platte löst dafür keine zweite Vorwarnung aus.

Erkennt PrintOps anhand des Druckerstatus eine erreichte programmierte
Slicer-Pause, verwendet es die eigene Vorlage **Slicer Pause Reached**.
Die Meldung geht an die für den Drucker aktivierten Fehlerkanäle und
erscheint in Webhooks als `print_pause_scripted`. Wenn der Drucker den
Pausencode und die Pausenstufe nacheinander übermittelt, wartet PrintOps
mit der Zuordnung des Pausencodes auf die Stufenangabe. Gleichzeitig
gemeldete Druckerfehler werden weiterhin als Fehler zugestellt.

## Drucker-Verbindungsprüfung wiederholen

Beim Anlegen oder Bearbeiten eines Druckers zeigt PrintOps fehlgeschlagene
Verbindungsprüfungen im Formular an. Über **Erneut versuchen** prüfst du die
aktuellen Angaben noch einmal. Wenn du Adresse, Seriennummer oder Zugangscode
änderst, verschwindet die alte Warnung und der nächste Speicherversuch prüft die
neuen Angaben. Die Seriennummer lässt sich beim Anlegen ändern. Mit **Trotzdem
speichern** übernimmst du die angezeigten Angaben bewusst trotz der Warnung.
Während der Prüfung bleiben die Eingaben gesperrt. Mit **Abbrechen** schließt
du den Dialog, ohne die Änderungen zu speichern.

## Wartung pro Drucker

Für Wartungsaufgaben gilt das eingestellte Intervall je Drucker, auch
direkt nach dem Eintrag im Verlauf. Ein erkannter Verbindungsabbruch
unterbricht die Erfassung der Druckstunden. Nach dem erneuten Verbinden
beginnt die Erfassung mit einem neuen Zeitbezug.

Die Aktion zum Entfernen einer Zuweisung betrifft einen Drucker. Das Löschen
einer benutzerdefinierten Wartungsaufgabe entfernt deren Zuweisungen und Verlauf
auf allen Druckern.

## AMS, RFID und Druckeralarme

Ein abgelehnter RFID-Refresh wird sichtbar gemeldet. Der zusätzliche
Legacy-Fallback steht nur bei unterstützten Modellen im Leerlauf zur
Verfügung. RFID-Konflikte zeigen die bereits zugeordnete Spule; die Tray-UUID
kann unabhängig von der Tag-UID gelöscht werden.

AMS-Belegung wird anhand der Statusmeldung geführt. Eine Spule wird nicht
allein wegen einer leeren Herstellerkennung als entfernt behandelt.
Kalibrierungsprofile bleiben an Druckermodell, Düsen- und Flow-Kontext gebunden.

HMS-Alarme zeigen den Herstellertext und die tatsächliche Alarmstufe.
Unbekannte Fehler bleiben mit ihrem vollständigen Code einsehbar. Eigene
Aktionsdaten und die Zuordnung zum Druckauftrag bleiben erhalten. Die zwölf
bisherigen Oberflächensprachen werden weiterhin unterstützt.

## Stützmaterial im AMS zuordnen

PrintOps übernimmt den passenden Stützmaterial-Typ aus bekannten
Bambu-Profilkennungen. Ein erkennbares eigenes Stützprofil behält seine
Kalibrierungskennung. Ohne Cloud-Verbindung zeigt die Spulenauswahl
die passenden eingebauten Profilkennungen. Bei der Auswahl eines Profils wie
**Bambu Support For PLA** setzt das Spulenformular die Marke auf **Bambu**
und den Subtyp auf **Support**. Ein alter Eintrag mit dem Namen
**Bambu PLA-CF** bleibt beim Bearbeiten oder Kopieren eine PLA-CF-Spule.

## Vollbackup und Wiederherstellung

Unter **Einstellungen → Backup** kannst du ein Vollbackup herunterladen oder
eine Sicherung wiederherstellen. Die Sicherung enthält die Datenbank sowie
das konfigurierte Archivverzeichnis einschließlich der verwalteten Bibliothek.
Verweise auf externe Bibliotheksordner bleiben erhalten. Die Dateien dieser
externen Ordner sicherst du separat.

PrintOps verarbeitet ZIP-Dateien im Hintergrund, damit die Oberfläche während
der Archivarbeit erreichbar bleibt. Beim Austausch der Datenbank und der
Dateien pausiert PrintOps vorübergehend den Zugriff auf Anwendungsdaten.
PrintOps schließt laufende MJPEG-Kamerastreams und wartet kurz auf andere
Zugriffe. Wiederhole die Wiederherstellung, falls PrintOps einen Konflikt
meldet. Starte PrintOps nach einer erfolgreichen
Wiederherstellung neu.

Ein PostgreSQL-Export bricht ab, wenn die portable SQLite-Datei einen
Dezimalwert nur gerundet speichern könnte. Die bisherige Sicherung bleibt
in diesem Fall erhalten.

## Wöchentliche lokale Sicherung

PrintOps plant die erste wöchentliche Sicherung für denselben Wochentag
der nächsten Woche zur eingestellten lokalen Uhrzeit. Der Termin bleibt
über Neustarts hinweg gespeichert. Falls die Anwendung zum Termin aus
war, holt sie die fällige Sicherung einmal nach. Der nächste Termin folgt
wieder dem ursprünglichen Wochentag zur eingestellten lokalen Uhrzeit.
Fällt die Zeit im Frühjahr in die übersprungene Stunde, beginnt die
Sicherung nach der Umstellung. Im Herbst gilt beim Zurückstellen die erste
der beiden gleichlautenden Uhrzeiten.

## Erste Git-Sicherung erstellen

Wähle ein privates GitHub-Repository und lege den gewünschten Backup-Branch in
PrintOps fest. PrintOps schreibt ausschließlich in diesen Branch. Bei einem
leeren Repository versucht PrintOps, ihn beim ersten Backup zu initialisieren.
Wenn GitHub die Initialisierung ablehnt, bricht die Sicherung mit einer Meldung
ab, die den Branch und den HTTP-Status nennt. Lege den gewünschten Branch mit
einem ersten Commit an und starte die Sicherung erneut. Nach einem erfolgreichen
Backup stehen die gesicherten Kategorien im konfigurierten Branch für die
Wiederherstellung zur Verfügung. Ein unveränderter zweiter Lauf erzeugt keinen
weiteren Backup-Commit.

## Git-Sicherung wiederherstellen

Die Git-Sicherung des nativen Spulenbestands enthält den letzten Druckeinsatz
und den gespeicherten Verbrauchswert vom letzten Zurücksetzen der Anzeige. Ältere Sicherungen ohne diese Werte behalten
die lokalen Angaben beim Überschreiben. Ist ein Druck in der Sicherung noch
aktiv, übernimmt PrintOps ihn auf einer neuen Instanz als abgebrochen. Hat
dieselbe Instanz den Druck bereits abgeschlossen, bleibt das lokale Ergebnis
beim Überschreiben erhalten.

## Diagnosebericht prüfen und senden

Stoppe die Aufzeichnung nach dem Reproduzieren des Fehlers. PrintOps zeigt
deine Beschreibung, etwaige Anhänge und die aufgenommenen Debug-Protokolle
zur Prüfung an. **Senden** übermittelt den Bericht mit den Systemdiagnosen.
Mit **Verwerfen** löschst du den Entwurf.

## Zwei-Faktor-Authentifizierung eines Benutzers zurücksetzen

Administratoren mit Benutzerbearbeitungsrecht öffnen den betroffenen Benutzer
unter **Benutzer und Sicherheit** und wählen **Zwei-Faktor-Authentifizierung
zurücksetzen**. Falls PrintOps dein lokales Admin-Passwort verlangt, bestätige
damit den Vorgang. Authenticator, E-Mail-Codes und Wiederherstellungscodes
des Benutzers werden entfernt und seine Sitzungen beendet.

## Nach dem Upgrade

Die Datenbankerweiterungen werden beim Start additiv angewendet. Vorhandene
Bestands- und Auftragsdaten sowie historische Material-IDs bleiben bestehen.
Führe vor einem produktiven Upgrade die übliche Datensicherung durch.

Die einzelnen Änderungen, ihre Grenzen und die softwareseitigen Prüfergebnisse
stehen im [Umsetzungsbericht](upstream-implementation-2026-10-11.md). Die dort
dokumentierten API-, MQTT- und Browserprüfungen ersetzen keine Abnahme eines
physischen Druckers mit seiner konkreten Firmware.

## Orca-Cloud-Filamente im AMS konfigurieren

Verbinde dein Orca-Cloud-Konto und öffne auf der Druckerkarte oder in SpoolBuddy
„Slot konfigurieren“. Wähle das Orca-Filament und ein dazu passendes K-Profil.
PrintOps verwendet die eigene Filament-ID des Profils. Fehlt sie, sucht es in den
übergeordneten Profilen und anschließend im bekannten Bambu-Katalog. So kann
OrcaSlicer beim Synchronisieren der Filamente den passenden Preset erkennen.

Wenn keine nutzbare ID gefunden wird, erhält der Slot das generische Filament
für das Material. Ein Hinweis erklärt, ob die ID fehlt, die Cloud-Abfrage
fehlgeschlagen ist oder die Orca-Berechtigung fehlt. Eine vorhandene
Cloud-Verknüpfung wird durch diesen Hintergrundzugriff nicht gelöscht.

Beim Wechsel auf ein anderes Filament wird das bisher aktive K-Profil nicht
automatisch übernommen. Du kannst ein passendes Kalibrierungsprofil auswählen.
Lokale und Spoolman-Spulen verwenden denselben Orca-ID-Abgleich; ihre bestehenden
Material-, Bestands- und Trocknungsregeln gelten weiterhin.

Änderst du den Slot später am Drucker oder in OrcaSlicers Device-Ansicht, blendet
PrintOps einen gespeicherten Presetnamen aus, sobald der Drucker eine andere
Filament-ID meldet. Alte Zuordnungen ohne aufgezeichnete ID bleiben lesbar.
Eine erneute Konfiguration speichert die tatsächlich verwendete ID.

Diese Erweiterung gehört zu [O02 / Issue #200](https://github.com/ichwars/PrintOps/issues/200).


Bei einer Orca-Vorlage ohne Filament-ID verwenden die Slot-Konfiguration und die Kalibrierung dieselbe vollständige generische Filamentliste, einschließlich PPS-CF, PPA-CF/PPA-GF, BVOH, PHA und EVA. Die Warnung nennt das tatsächlich konfigurierte Material. Gibt es keine sichere generische ID, etwa für PEEK ohne eigene Drucker-ID, bleibt die Slot-Konfiguration unverändert und zeigt einen Fehler; Inventarzuweisungen bleiben ausstehend. RFID-Abgleich und spätere Einlegevorgänge behalten eine bereits vom Drucker gemeldete Filament-ID und deren Kalibrierung, ohne auf die Orca-Zugangsdaten anderer Benutzer zuzugreifen.

## Bei verbundenen Anwendungen mit PrintOps anmelden

Aktiviere zunächst die PrintOps-Authentifizierung. Unter **Einstellungen →
Integrationen → API & Metriken → Verbundene Anwendungen** können Administratoren
mit `settings:update` eine Anwendung samt exakter Rückruf-URL registrieren. Speichere
Client-ID und Client-Geheimnis auf dem Server der externen Anwendung. Das Geheimnis
wird nur beim Erstellen und Erneuern angezeigt; kopiere es direkt und schließe
danach die Anzeige.

Beim Aufruf der externen Anmeldung zeigt PrintOps den Anwendungsnamen, das Konto,
die bestätigte Rückruf-URL und die geteilten Identitätsdaten. Erlaube oder verweigere
die Anmeldung ausdrücklich. Geteilt werden Benutzer-ID, Benutzername, E-Mail,
Gruppen, Administratorstatus und aktuelle Berechtigungen. Die Anwendung erhält
eine Momentaufnahme dieser Daten; sie erhält weder dein PrintOps-Anmeldetoken noch
Zugriff auf die PrintOps-API. Auch eine zuvor erlaubte Anwendung fragt erneut.

Über die Anwendungsverwaltung lassen sich Name und Rückruf-URL bearbeiten,
Anwendungen deaktivieren oder löschen und Geheimnisse erneuern. Erneuern,
Deaktivieren, Löschen und Änderungen der Rückruf-URL machen ausstehende
Anmeldecodes ungültig. Nach einer Geheimniserneuerung muss die externe Anwendung
das neue Geheimnis verwenden. Die externe Anwendung verwaltet ihre eigenen
Sitzungen; deren Abmeldung wird dadurch nicht rückwirkend ausgelöst.

Die [Integrationsanleitung für Entwickler](connected-applications.md) beschreibt
PKCE, Statusprüfung und den einmaligen Code-Austausch. Die Begleit-Wiki war nicht
verfügbar; die Anleitung bleibt daher im vorhandenen Dokumentationsverzeichnis.

## O06: Streaming-Overlay und OBS-URL

Unter **Einstellungen → Geräteverwaltung → Kameras → Kamera-API-Tokens**
steht der Streaming-Overlay-Builder für Nutzer mit Drucker-Lesezugriff und
Kameraberechtigung. Wähle Drucker, Schriftgröße, Bildrate und die gewünschten
Felder. Modell und Temperaturen sind optional. Das Overlay verwendet die
rahmenlose Darstellung auch bei bestehenden URLs mit dem Parameter `artwork`.
Die Vorschau ist zunächst ausgeschaltet. Ein Klick startet sie, eine Änderung
der Optionen schließt sie wieder. Kopiere die Overlay-URL über den Kopierbutton neben dem URL-Feld in eine
OBS-Browserquelle. Der bestehende Kamera-Quell-URL-Builder bleibt separat.

Erstelle zum Teilen einen langlebigen Token mit dem Geltungsbereich **Overlay**
und füge ihn in das Tokenfeld ein. Anmeldetokens gehören nicht in diese URL.
Bewahre die URL wie ein Zugangsdokument auf; der Token kann im selben Bereich
widerrufen werden. Beim Neuladen bleibt der Streaming-Token in der URL, ohne
zum PrintOps-Anmeldetoken zu werden. Ein Overlay-Token erhält ausschließlich
Overlay-Daten für die aktuell für seinen Besitzer erlaubten Drucker; er öffnet
keine vollständigen Drucker-, Einstellungs- oder globalen WebSocket-APIs.

Die Temperaturanzeige zeigt vorhandene Istwerte für Druckbett, beide Düsen und
bei entsprechend ausgestatteten Modellen die Kammer. Sollwerte erscheinen nur
während des Aufheizens. Interne MQTT-Flags und Zeitstempel werden nicht geteilt.
Ohne Sensorwerte bleibt die Temperaturzeile verborgen. Kameraabbrüche werden
still mit begrenzten Wiederholungen behandelt. Da MJPEG-Bilder im Browser keine
Frame-Zeit bereitstellen, erneuert eine 60-Sekunden-Verbindungsfrist auch stumme
Verbindungen. Sie erneuert auch gesunde Kameraverbindungen alle 60 Sekunden.
Die begrenzten Fehlerwiederholungen verhindern eine schnelle Endlosschleife.
Nach drei erfolglosen Erneuerungen stoppt sie; ein erfolgreiches
Laden setzt das Wiederholungsbudget zurück.

Overlay-Links und Kameraabrufe beachten die aktuell erlaubten Drucker des
Token-Besitzers. Der Builder bietet nur diese Drucker an. Bei aktivierter
Authentifizierung ist vor Kopieren oder Vorschau ein Overlay-Token nötig;
OBS besitzt keine Browser-Anmeldesitzung. Ohne Authentifizierung bleibt der Token
optional. Der RTSP-Proxy nimmt keine Overlay-Token an, da ihm eine vertrauenswürdige
Druckerbindung fehlt; dafür bleiben die bisherigen Camera-Stream-Token verfügbar.
Beim Löschen eines Druckers werden dessen Benutzerfreigaben entfernt. Nach dem
Entfernen der letzten Freigabe bleiben keine Drucker erlaubt, auch nach Neustart
oder Benutzerbearbeitung. Uneingeschränkten Zugriff stellt ein Administrator nur
durch die ausdrückliche Auswahl „Alle Drucker“ wieder her. Eine einmalige
Startmigration erhält die bisherige uneingeschränkte Bedeutung historischer
leerer Freigabelisten. Ihre interne Migrationsmarkierung bleibt beim Zurücksetzen
der Einstellungen und in vollständigen Datenbanksicherungen erhalten. Gleichzeitige
Freigabeänderungen und Druckerlöschungen werden innerhalb der Datenbank serialisiert;
bei einem Sperrzeitlimit kann die Anfrage erneut gesendet werden.

## Umgebungstrocknung erst bei anhaltend hoher Luftfeuchtigkeit

Öffne **Einstellungen → Lager & Material → Filament** und aktiviere die
Umgebungstrocknung. Das Feld **Anhaltend hohe Luftfeuchtigkeit (Minuten)**
legt fest, wie lange die Feuchtigkeit über dem jeweils wirksamen AMS-Grenzwert
liegen muss. Erlaubt sind ganze Zahlen von 0 bis 240. Der Standardwert 0 startet
wie bisher sofort; beispielsweise 15 wartet auf 15 Minuten anhaltend hohe Werte.

Jeder Drucker und jede AMS-Einheit sammelt die Zeit getrennt. Ein Wert am oder
unter dem Grenzwert, ein Grenzwert- oder Materialwechsel, eine Unterbrechung der
Verbindung und das Deaktivieren der Umgebungstrocknung starten die Wartezeit neu.
Fehlende Sensorwerte zählen nicht als niedrige Feuchtigkeit und können keinen
Start auslösen. Fehlen Beobachtungen länger als vier Scheduler-Intervalle
(mindestens 120 Sekunden), beginnt die Wartezeit ebenfalls von vorn. Nach einem
Neustart wird erneut gewartet. Eine gestartete oder bereits laufende Trocknung
verbraucht die gesammelte Zeit; die eingestellte Trocknungsdauer läuft ohne
vorzeitigen Feuchtigkeitsstopp weiter.

Trocknung vor geplanten Warteschlangendrucken bleibt von dieser Wartezeit
unabhängig. Ist ausschließlich Trocknung beim Drucken aktiv, startet sie weiterhin
sofort auf geeigneter Hardware. Sind Umgebungstrocknung und Trocknung beim Drucken
zusammen aktiv, gilt die Wartezeit auch während des Druckens; die reduzierte
Trocknungstemperatur bleibt wirksam. Druckerreservierungen, freie Druckplatten,
Druckerzustand, Firmware und Leistungsgrenzen bleiben Voraussetzung für einen
Start. Manuell gestartete Zyklen werden nicht als automatische Zyklen übernommen
und nicht von der automatischen Steuerung gestoppt.

Zum Schutz manueller Trocknung erhält ein neu automatisch gestarteter Zyklus
keine automatische Stop-Berechtigung. Eine erfolgreiche MQTT-Veröffentlichung,
eine Bestätigung und später gemeldete Restzeit reichen nicht aus, um ihn von
einem inzwischen manuell gestarteten Zyklus sicher zu unterscheiden. Auch eigene
automatische Zyklen laufen deshalb bis zum Ende der Firmware-Dauer weiter:
Das Deaktivieren der Automatik oder das Entfernen künftiger geplanter Drucke
stoppt sie nicht. Explizite manuelle Bedienung und separat reservierte
Trocknungspläne behalten ihre bisherigen Abläufe.

Bei `queue_drying_block=false` kann ein Drucker im Zustand `PAUSE` dadurch bis zum
Ende der Trocknung warten; die Automatik unterbricht diesen unklar zugeordneten
Zyklus nicht mehr für einen Warteschlangendruck. Meldet der Drucker `IDLE`, kann
die vorhandene Zustandsprüfung weiterhin einen Druckstart auswählen, ohne zuvor
die Trocknung zu stoppen. Das beschreibt die Softwareentscheidung und garantiert
keinen erfolgreichen physischen Druckstart während der Trocknung.

Solange nach einer Startveröffentlichung noch kein laufender Zyklus gemeldet
wurde, unterdrückt PrintOps weitere Startbefehle für dieselbe AMS-Einheit für
vier Scheduler-Intervalle, mindestens 120 Sekunden. Während dieser begrenzten
Unsicherheit bleibt auch das Warmhalten des Druckbetts gesperrt, selbst bei
noch gemeldeter Restzeit 0. Positive Trocknungsrestzeit sperrt das Warmhalten
weiterhin unabhängig davon. Nach Ablauf der Unsicherheit kann ein neuer Versuch
folgen; Umgebungstrocknung mit Wartezeit benötigt dafür erneut frische Messungen
über die volle eingestellte Dauer.

## Python unter macOS für das lokale Netzwerk freigeben

Bei nativer macOS-Installation prüft PrintOps nach dem Aufbau der Python-Umgebung
und bei abgeschlossenen macOS-Updates die Signatur des tatsächlichen
Python-Interpreters und einer vorhandenen Framework-App. Nur eindeutig
unsignierte Ziele erhalten eine Ad-hoc-Signatur. Vorhandene Ad-hoc- und
Developer-ID-Signaturen bleiben erhalten; ein unbekannter Prüffehler verändert
das Ziel nicht. Ein Homebrew-Python-Upgrade kann einen neuen Interpreterpfad
verwenden, deshalb erfolgt die Prüfung bei jedem ausgeführten Update erneut.
Auch die erste Aktualisierung einer älteren nativen Installation bereitet die
Identität nach erfolgreicher PDF-Runtime-Prüfung vor dem Dienstneustart vor.

Die Signatur bereitet die Identität vor. Bestätige die Netzwerkfreigabe selbst
im macOS-Dialog oder unter **Systemeinstellungen → Datenschutz & Sicherheit →
Lokales Netzwerk** für den betreffenden Python-Eintrag. Nach einem Python-Upgrade
kann eine neue Freigabe nötig sein. Fehlende Signierwerkzeuge und fehlgeschlagene
Signierungen erzeugen Warnungen, ohne Installation oder Update abzubrechen.
Ein ansonsten kompatibler älterer Branch ohne Signierhilfe bleibt installierbar;
eine Warnung verweist für die automatische Vorbereitung auf einen neueren Branch.

Die [native Installationsanleitung](../install/README.md#macos-local-network-access)
beschreibt die Wiederholung als Installationsbenutzer und die Prüfung bei
Warnungen. Die Softwaretests verwenden gemockte Befehle; eine reale macOS-
Netzwerkfreigabe und Druckerkommunikation wurden damit nicht geprüft.

Diese Erweiterung gehört zu [O09 / Issue #208](https://github.com/ichwars/PrintOps/issues/208).

## O12: Objekte auf der Bauplatte überspringen

Öffne während eines laufenden oder pausierten Drucks mit mehreren erkannten
Objekten die Objektauswahl auf der Druckerkarte oder in der Kameraansicht.
Klicke ein Objekt in der Bauplattenvorschau oder in der Liste an; ein erneuter
Klick hebt die Auswahl auf. Die vergrößerte Vorschau verwendet dieselbe Auswahl.
Bereits übersprungene Objekte lassen sich nicht erneut auswählen. Ist keine
Auswahlmaske verfügbar, bleibt die Auswahl über die Objektliste möglich.

„Ausgewählte überspringen“ öffnet zunächst eine Bestätigung. Bei Auswahl aller
verbleibenden Objekte warnt sie vor dem Ende des Drucks. Der Befehl wird erst
nach der Bestätigung gesendet. Die Objektdaten werden alle fünf Sekunden
aktualisiert: Verschwundene oder inzwischen übersprungene Objekte fallen aus
der Auswahl, auch bei bereits geöffneter Bestätigung. Andere aktive Auswahlen
bleiben erhalten. Ohne verbleibende Auswahl ist die Bestätigung gesperrt.

Die Oberfläche erlaubt das Überspringen erst nach der ersten Druckschicht und
mit `printers:control`. Objektlisten benötigen `printers:read`; beide
Objekt-Endpunkte beachten zusätzlich die Druckerfreigaben des Benutzers oder
API-Keys. Eine leere Freigabeliste erlaubt keinen Drucker. Die vorhandenen
Prüfungen auf einen verbundenen Drucker, bekannte Objekt-IDs und eine
Trocknungsreservierung bleiben wirksam. Der MQTT-Befehl ist nur im Zustand
`RUNNING` oder `PAUSE` möglich. Objekt-IDs und Vorschauen stammen aus den vom
Drucker beziehungsweise Slicer bereitgestellten Daten; die Softwareprüfung
ersetzt keine Abnahme mit konkretem Druckermodell und Firmware.

Die Bauplattenauswahl war bereits vorhanden. O12 ergänzt die Prüfung des
gerenderten Ablaufs und behebt veraltete Auswahlen sowie die Druckerbindung der
beiden Objekt-Endpunkte. Die Softwaretests und Browserfixtures verwenden
ausschließlich simulierte Transportantworten und steuern keinen Drucker.

Diese Prüfung gehört zu [O12 / Issue #214](https://github.com/ichwars/PrintOps/issues/214).

## Kartentext und Symbole (O13a)

Auf der Druckerseite lässt sich unter „Ansicht“ beziehungsweise in der
Ansichtsleiste „Kartentext und Symbole“ auf 90, 100, 110 oder 120 Prozent
einstellen. 100 Prozent ist der unveränderte Standard. Die Auswahl verändert
Text und kleine Symbole im Karteninhalt unabhängig von den Kartengrößen
S/M/L/XL. Überschriften, Vorschaubilder, Dialoge und Kamerafenster behalten
ihre eigenen Größen. Die Kamerawand hat keine Kartenskalierung.

Die Auswahl wird nur in diesem Browser für das angemeldete Konto gespeichert.
Ein anderes oder neu angelegtes Konto übernimmt sie nicht; auch eine
wiederverwendete numerische Benutzer-ID ändert das nicht. Dafür ergänzt die
Benutzerantwort ein öffentliches, dauerhaftes `sub` aus der bereits vorhandenen
Kontoidentität. Ohne Anmeldung bei ausdrücklich deaktivierter Authentifizierung
gilt die Auswahl für diesen Browser und diese Installation. Während die
Anmeldung lädt sowie für synthetische API-Key-Benutzer ohne Kontoidentität ist
die Einstellung gesperrt. Das gilt auch nach einer fehlgeschlagenen Abfrage des
Authentifizierungsstatus, bis eine erneute Abfrage erfolgreich ist.
Blockierter Browserspeicher erlaubt die Auswahl
weiterhin im aktuellen Tab. Die Auswahl von 100 Prozent entfernt die
gespeicherte Abweichung.

Die Softwareprüfung verwendet simulierte Druckerdaten und steuert keinen
physischen Drucker. Sie gehört zu [O13a / Issue #216](https://github.com/ichwars/PrintOps/issues/216).

## Externe Spule auf Druckerkarten ausblenden (O13b)

Bei Druckern mit AMS und externer Spule lässt sich die externe Spulendarstellung
über das Augensymbol rechts in der Filament-Kopfzeile ausblenden. Standardmäßig
bleibt sie sichtbar. Dasselbe Symbol blendet sie wieder ein und ist auch per
Tastatur erreichbar. Ohne aktuell gemeldetes AMS erscheint die externe Spule
stets, selbst wenn sie vorher ausgeblendet wurde. Meldet sich das AMS wieder,
gilt die gespeicherte Auswahl erneut.

Die Einstellung gilt nur für diese Browserinstallation, diesen Server, das
verifizierte Benutzerkonto und die Druckerseriennummer. Bei deaktivierter
Authentifizierung gilt sie für die lokale Appliance-Ansicht. Ungeklärter
Anmeldestatus oder fehlende Seriennummer lassen die externe Spule sichtbar;
bei gesperrtem Browserspeicher gilt die Auswahl nur bis zum Neuladen.
Kartengröße S/M/L/XL sowie die unabhängige Text- und Symbolskalierung bleiben
separat einstellbar.

Ausgeblendet wird ausschließlich die Darstellung. Um deren bisherige Aktionen
(Laden, Entladen, Konfigurieren und Spulenzuweisung) zu erreichen, zunächst
„Externe Spule anzeigen“ wählen. Berechtigungen, Zuordnungen, Bestand und
Druckerstatus ändern sich dadurch nicht. Tag-Verknüpfungen und deren Aufhebung
bleiben an den bestehenden Einstellungs-/Inventar-Einstiegen verfügbar.
Die Anzeigeoption sendet keine Befehle an den Drucker und gehört zu
[O13b / Issue #218](https://github.com/ichwars/PrintOps/issues/218).

## PostgreSQL-Pool prüfen (O14)

Beim Start warnt PrintOps, wenn der konfigurierte Pool eines Worker-Prozesses
mehr Verbindungen öffnen könnte als PostgreSQL außerhalb seiner bekannten
Reserven erlaubt. Die Warnung nennt Poolgröße, Überlauf und Servergrenze sowie
die Einstellungen `DB_POOL_SIZE` und `DB_MAX_OVERFLOW`. Abfragefehler bleiben
eine kurze Warnung; SQLite benötigt keine PostgreSQL-Abfrage.

Die Standards bleiben PostgreSQL `20 + 20` und SQLite `20 + 200`. Eine passende
Poolgröße für einen Worker garantiert keine Kapazität für weitere Worker und
andere Clients. Details und Grenzen stehen in der
[Datenbank-Poolkonfiguration](database-pool-configuration.md).
Die Ergänzung gehört zu [O14 / Issue #224](https://github.com/ichwars/PrintOps/issues/224).

## Orca-Sidecar nativ auf ARM64 betreiben

Für 64-Bit-ARM-Linux steht eine lokal baubare OrcaSlicer-Variante bereit. Starte
den optionalen Sidecar mit `docker-compose.yml` und `compose.native.yml` aus
`slicer-api/`. Die genaue Installation und die gepinnten Quellen stehen in der
[Sidecar-Anleitung](../slicer-api/README.md). Aktiviere anschließend unter
**Einstellungen → Slicer** die Slicer-API und trage die vom PrintOps-Backend
erreichbare Sidecar-URL ein. Die bisherige AMD64-Konfiguration bleibt verfügbar.

Die native Variante verwendet den vorhandenen HTTP-Wrapper mit expliziten
Drucker-, Prozess- und Filamentprofilen samt Vererbungsauflösung. Sie erweitert
nur OrcaSlicer; Bambu Studio erhält dadurch keine ARM64-Unterstützung.
Speicherbedarf und Laufzeit hängen vom Modell ab; ein Betrieb mit 2 GB RAM wurde
nicht gemessen. Bei ungeeigneter Hardware kannst du den Sidecar auf einem
separaten Linux-Rechner betreiben oder den lokalen Desktop-Slicer verwenden.

Die Ergebnisse und Grenzen aller ausgewählten optionalen Erweiterungen stehen
im [optionalen Umsetzungsbericht](optional-upstream-implementation-2026-10-14.md).

## MQTT-Steckdosen als Stromzähler verwenden

Eine als MQTT konfigurierte Steckdose liefert weiterhin ihre Messwerte. Zum
automatischen Aufwecken oder Abschalten eines Druckers braucht PrintOps eine
separat konfigurierbare Steckdose mit Schaltfunktion. Wird eine schaltbare
Steckdose auf MQTT umgestellt, verwirft PrintOps ihre ausstehende Abschaltung.
PrintOps prüft den gespeicherten Steckdosentyp unmittelbar vor dem
Schaltaufruf. Ein bereits gestarteter Schaltaufruf kann während der Umstellung
noch am Gerät ankommen.
