# Filamentzuordnung und Freigabe der Druckwarteschlange

Die Warteschlange prüft einen Auftrag am Drucker, der ihn tatsächlich ausführen
soll. Gespeicherte AMS-Tray-IDs gehören zu diesem einen Drucker. Wird ein Auftrag
auf einen anderen Drucker oder auf „beliebiger Drucker dieses Modells“ umgestellt,
werden die bisherigen druckerspezifischen Zuordnungen neu ermittelt. Eigene
Auftrags-, Platten-, Qualitäts- und Lagerbezüge bleiben bestehen.

## Zeitachse der Warteschlange

Der Zeitraum der Zeitachse lässt sich auf 2, 6, 12 oder 24 Stunden einstellen.
Die Pfeile verschieben die Ansicht jeweils um den halben Zeitraum.
Dicht aufeinanderfolgende Aufträge erscheinen bei Bedarf in getrennten Zeilen
desselben Druckers. Jeder Balken öffnet den zugehörigen Auftrag.

## Vorheizen und Temperatur halten

Während ein Queue-Auftrag auf die Solltemperaturen wartet oder sie hält, zeigen
Druckerkarte, Queue und Kamerawand dieselbe Phase und die verbleibende Zeit.
Die Anzeige weist auf eine erreichte Wartebegrenzung hin. Wer den Auftrag
bearbeiten darf und für den zugewiesenen Drucker freigegeben ist, kann in der
Queue mit **Jetzt starten** die Wartephase beenden. Der laufende Dispatcher
setzt den Auftrag fort.

## Aufträge duplizieren

Die Aktion **Duplizieren** hängt eine unabhängige Kopie eines wartenden oder
laufenden Auftrags an die Warteschlange an. Quelle, Platte und Druckoptionen
bleiben erhalten, wenn das Konto die Quelle verwenden darf. Die Kopie erhält
einen eigenen Lauf ohne alten Termin, vorherige Verbrauchsbuchung oder
Bestätigung für zu wenig Filament. Bei einem Modellauftrag wird der Drucker
erneut ermittelt.

## Material, Farbe und verfügbare Menge

Eine gespeicherte Zuordnung wird gegen die aktuell gemeldeten Materialien des
Druckers geprüft. Bereits passende manuelle Zuordnungen bleiben erhalten;
fehlende Slots werden ergänzt, sobald passende Spulen geladen sind. Der Matcher
berücksichtigt die tatsächlich gedruckte Platte und bei mehreren Düsen deren
Filamentzuführung. Zwei erforderliche Slots erhalten verschiedene Spulen.

„Farbe zwingend zuordnen“ verlangt die genaue Farbe und, soweit beide Seiten sie
melden, dieselbe Filamentvariante. Ein gleiches Grundmaterial in einer anderen
Farbe genügt dann nicht. Ohne diese Vorgabe gelten weiterhin die vorhandenen
Farbpräferenzen und Materialäquivalenzen. Meldet das zugeordnete AMS-Fach nach
dem Datei-Upload eine abweichende Farbe, bleibt der Auftrag vor dem Druckstart
in der Warteschlange und nennt das benötigte Filament. Nach dem Wechsel auf
die passende Spule kann der Auftrag über **Druck starten** erneut geprüft werden.

Für einen Modellauftrag werden passende Drucker vor der Zuweisung geprüft.
Ein Drucker mit genügend erfasstem Filament wird einem passenden Drucker mit zu
wenig Filament vorgezogen. Kann kein passender Drucker genügend Material bieten,
bleibt der Auftrag zur Bestätigung zurückgehalten. Ein wegen geringer Restmenge
zurückgehaltener Modellauftrag kann auf einen anderen freien Drucker wechseln,
wenn dort die benötigten Mengen vollständig bekannt und ausreichend sind.
Unbekannte Restmengen genügen für diesen automatischen Wechsel nicht. Der bisherige
Drucker wird dabei nicht automatisch freigegeben, während jemand eine Spule lädt.

Bei eingeschalteter Authentifizierung verwendet ein automatischer Wechsel die
aktuellen Druckerfreigaben des aktiven Erstellers. Ein unbekannter, gelöschter oder
inaktiver Ersteller und eine leere Druckerfreigabe erlauben keinen solchen Wechsel.
Aufträge mit mehreren Modellvarianten bleiben bei einer Mengenbestätigung stehen,
damit keine andere Quelldatei unbemerkt an ihre Stelle tritt.

## Lagerspule für einen späteren Modellauftrag wählen

In der Filamentauswahl eines Modellauftrags findest du aktive Lagerspulen mit
RFID-Kennung aus dem lokalen Inventar. Wähle die gewünschte Spule je Filamentslot.
PrintOps wartet auf ihre frische Kennung in einem passenden AMS-Fach und prüft
sie erneut unmittelbar vor dem Druckbefehl. **Trotzdem drucken** bestätigt
eine kurze Restmenge. Für den gewählten Spulenbezug bleibt die Kennung erforderlich.

Model-based jobs can select an active RFID spool from local inventory for each
filament slot. PrintOps waits for fresh identification in a compatible AMS slot
and checks it again immediately before dispatch. **Print Anyway** can accept a
quantity shortage. The selected spool still requires identification.

## Mischfilamente am P3C

Bei bereits in Bambu Studio geslicten Platten mit einer AMS 3P am P3C
enthält der Druckbefehl Platzhalter für die eindeutig ausgewiesenen
Mischfilamente. PrintOps gleicht das Projekt und die gewählte Platte ab.
Für die Platzhalter müssen alle verwendeten physischen Steckplätze in der
AMS 3P liegen und durch einen aktuellen Bericht belegt sein. Zusätzlich
angeschlossene Standard-AMS oder AMS-HT können im Status erscheinen. Bei
Meldungen dieser Einheiten behält der AMS-3P-Bericht seinen ursprünglichen
Zeitstempel. Der Filamentbedarf und die gespeicherte Spulenzuordnung
verwenden die physischen Steckplätze.

## Fehlendes Filament bestätigen

Kann ein benötigter Slot auf dem gewählten Drucker nicht zugeordnet werden,
wird der Auftrag bereitgestellt und nennt das fehlende Filament. **Druck starten**
prüft erneut. Fehlt es weiterhin, bietet der Dialog zwei Möglichkeiten:

- **Abbrechen** erhält den bereitgestellten Auftrag und seine Prüfung.
- **Trotzdem drucken** bestätigt die Filamentabweichung für diesen Auftrag und
  diesen Drucker. Die Warteschlange prüft sie dann nicht erneut vor dem Versand.

Eine bewusst neu gewählte Zuordnung zu einem anderen Material gilt ebenfalls als
Bestätigung. Ein unverändert gespeicherter alter Mapping-Eintrag gilt nicht als
neue bewusste Auswahl. Beim Wechsel des Druckers entfällt eine frühere Bestätigung,
wenn für den neuen Drucker keine neue Bestätigung mitgesendet wird. Andere Sperren,
etwa Druckerzustand, Plattenfreigabe, Trocknungsreservierung und Berechtigungen,
gelten weiterhin.

Beim manuellen Start prüft PrintOps die bekannten Materialien der
ausgewählten Platte gegen die aktuellen Gruppenfreigaben des
Auftragskontos. Bei Modellvarianten prüft die Warteschlange die gewählte
Quelldatei vor dem Start. Die Bestätigung einer Filamentabweichung
ändert die Gruppenfreigaben nicht.

## Externe Spule und Virtual Printer

Für einen Druck von der externen Spule zählt ausschließlich der Materialbedarf der
gewählten Platte. AMS-Trays, die nur andere Platten derselben Datei verwenden,
schalten den AMS für diese Platte nicht wieder ein. Fehlen die nötigen Quelldaten
oder ist eine Zuordnung ungelöst, wird daraus keine externe Zuführung geraten.
Bei Druckern mit mehreren Düsen bleibt die vorhandene Düsen-Routing-Semantik
maßgeblich.

Ein Virtual Printer für beliebige Drucker eines Modells übernimmt die
AMS-Abwahl des Slicers nicht: Der Slicer sieht den Virtual Printer, dessen spätere
physische Zuordnung noch offen ist. Ein an einen konkreten Drucker gebundener
Virtual Printer erhält dessen Auswahl, auch wenn die Slicer-Meldung verspätet
ankommt. Beim Einrichten von Spulen wird eine vorhandene Materialoberfläche, etwa
Matte oder Silk, bei der Wiederverwendung eines Slot-Presets berücksichtigt.
Explizit gewählte Preset-Identitäten und PrintOps-Kalibrierungsprofile bleiben
maßgeblich.

## Trocknung und Vorläuferfehler

„Trocknung blockiert die Warteschlange“ gilt für feste Drucker und Modellaufträge.
Ein Modellauftrag kann einen anderen freien Drucker wählen. Zeitlich geplante
Modellaufträge zählen beim automatischen Vortrocknen für alle aktiven passenden
Drucker ihres Standorts innerhalb der Erstellerfreigaben; manuell bereitgestellte
Aufträge lösen dadurch kein geplantes Vortrocknen aus.

Vor dem Druck wird ausschließlich die von PrintOps kontrollierte automatische
Trocknung beendet. Die aktivierte und vom Gerät unterstützte Funktion zum
Trocknen während des Drucks darf weiterlaufen. Eine Veröffentlichung eines Befehls
oder ein sichtbarer Timer begründet keine Stop-Berechtigung für fremde Läufe.
Ein geparkter Timer wird nur nach mindestens 150 Sekunden unverändertem positivem
Zähler und wiederholten frischen Inaktivmeldungen erkannt. Fortschritt, eine
aktive Phase, ein neuer Verbindungsnachweis oder ein Geräteeingriff entwerten
diesen Nachweis. Die dauerhaften Reservierungen der
[täglichen AMS-Trocknung](scheduled-ams-drying.md) bleiben unabhängig davon bestehen.

„Nur wenn der vorherige Druck erfolgreich war“ bezieht sich auf den tatsächlich
gewählten Drucker. Ein Modellauftrag wartet, wenn alle freien passenden Drucker
an dieser Sperre stehen. Die Modellfreigabe bestätigt nur Fehler des angezeigten
Modells im zulässigen Druckerbereich. Drucker- und Modellfreigaben ändern weder
das Ergebnis des früheren Drucks noch die Qualitätsbewertung.

## Stapel und Startfehler

Eine reine Gruppierung, deren Läufe alle fehlgeschlagen sind, erscheint als
**Fehlgeschlagen** im Stapelfilter. Ein Produktionsauftrag mit noch offenen
Sollmengen bleibt aktiv. Neue zugehörige Läufe können eine fehlgeschlagene
Gruppierung wieder aktivieren. Abbruch, Löschen, fehlende Quellen und endgültige
Startfehler aktualisieren die Stapelübersicht.

Ein verweigerter Dateiupload wartet auf einen späteren Versuch, statt die
Warteschlange auf einem nicht verfügbaren Drucker abzuarbeiten. Ein ausdrücklich
abgelehnter Start wird in beiden Wartephasen erkannt. Eine MQTT-Neuverbindung
sendet keine Befehle der vorherigen Verbindung erneut. Diese Abläufe ersetzen
keine Bestätigung des tatsächlichen Druckstarts durch den Drucker.

## Geplante Drucke bearbeiten

Der Druckdialog zeigt Datum und Uhrzeit in der lokalen Zeitzone des Browsers.
Ein leerer, ungültiger oder vergangener Termin blockiert das Speichern. Das gilt
auch für Uhrzeiten, die beim Wechsel auf Sommerzeit übersprungen werden. Bei
einem bestehenden Termin in der doppelt vorkommenden Stunde bleibt der bereits
gespeicherte Zeitpunkt erhalten, wenn Datum und Uhrzeit gleich bleiben.

Bei **Planen** zeigt der Druckdialog auch **Manuellen Start erfordern**. Beim
Wechsel aus der Warteschlange bleibt der bisherige Wert aktiv. Entferne das
Häkchen, wenn der Auftrag zum Termin automatisch anlaufen soll. Ist es gesetzt,
wartet der Auftrag weiter auf die manuelle Freigabe und zeigt den Termin in der
Warteschlange an. Die Freigabe hebt nur diese Wartebedingung auf.

## Scheduling staged jobs

Under **Schedule**, **Require manual start** shows whether a job also waits for
manual release. That choice is carried over when switching from **Queue**.
Clear the checkbox to allow an automatic start at the scheduled time. When it
is selected, the queue still shows the scheduled time and waits for manual
release. Releasing the job does not remove other dispatch conditions.

For a manual start, PrintOps checks known materials on the selected
plate against the job account’s current group allowlist. For model variants,
the queue checks the chosen source file before dispatch. Confirming a
filament mismatch leaves group permissions in force.

## API-Hinweise

Die Queue-API rechnet beim Bearbeiten eines Termins explizite UTC-Offsets in
UTC um. Die Antwort verwendet einen ISO-Zeitstempel mit `Z`.

- `GET /api/v1/queue/?status=pending,printing` akzeptiert mehrere durch Komma
  getrennte Statuswerte.
- `POST /api/v1/queue/7/start` kann bei fehlendem Filament `409` mit
  `detail.code = unmatched_filament` und einer Liste `detail.missing` liefern.
  Ein bestätigter Wiederholungsaufruf verwendet `?skip_filament_check=true`.
- `POST /api/v1/queue/model/X1C/resume` bestätigt Vorläuferfehler für das Modell.
  Erforderlich ist `queue:update_all`. Benutzerfreigaben, der Druckerbereich des
  API-Schlüssels und die Druckerfreigaben seines Besitzers begrenzen den Umfang.

Die Beispiele zeigen konkrete Ressourcenkennungen. Bei aktivierter
Authentifizierung gelten die vorhandenen Authentifizierungs- und
Besitzprüfungen auch für den manuellen Start.

## Reprinting a recorded plate

Reprinting from an archive, adding a replacement after production inspection,
and re-queueing a history entry initially select the plate that run printed.
If the source file no longer contains that plate, the dialog selects its first
available plate. Existing queue edits keep their recorded plate when available.
The selected card scrolls into view once; a summary beside the action buttons
shows the plate number and name. Further selections and per-plate quantities
remain editable before submission.

A reprint starts with a clear current failure reason and completion time. Earlier
run records and production inspections remain in the print history. If an expected
archive was deleted after dispatch was registered, an enabled auto-archive creates
a new entry; disabling auto-archive keeps that choice. The deleted source is not
reactivated. Existing queue deletion and active-print protection still apply.

A still-running print with the same printer job ID resumes its archive after a
restart. A different job ID starts a new run unless the current dispatch or the
same printer's running queue entry proves that the source is being reprinted.
Finished and cancelled rows remain historical. A superseded unfinished archive
is marked with the translated reason “No completion status received”. That reason
can be reviewed and saved without changing its stored cancellation status.

When a touchscreen-started print reports its complete 3MF filename as the job
name, PrintOps tries that file first and can match its existing live archive.
A model title that merely ends in “.3mf” still receives the appropriate sliced
file suffix; the two cases are distinguished by the reported file itself.

## Plate-clear confirmation per printer

Edit a printer and choose **Use app setting**, **Enabled**, or **Disabled** for **Require plate-clear confirmation**. Changing the setting requires permission to confirm a cleared plate. If enabled for that printer, the queue waits for confirmation after a completed or interrupted print, including after a reconnect. The printer card and WLED use the same setting. This preference controls confirmation and does not send any plate-changer command or track its magazine.
