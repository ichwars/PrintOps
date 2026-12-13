# Wartungsverlauf

Öffne **Wartung → Status**, klappe einen Drucker auf und wähle das Verlaufssymbol bei der gewünschten Aufgabe. Der Verlauf zeigt den Zeitpunkt, die Druckstunden und die gespeicherte Notiz für jedes Zurücksetzen dieser Aufgabe. **CSV herunterladen** exportiert denselben Verlauf. Die CSV speichert Zeitpunkte in UTC und Druckstunden als Dezimalzahl.

Über **Zurücksetzen** kannst du eine optionale Notiz zum durchgeführten Wartungsschritt erfassen. Der Zähler wird erst nach Bestätigung zurückgesetzt. Die Rolle mit **Wartung lesen** kann den Verlauf öffnen und exportieren. Zum Zurücksetzen ist **Wartung bearbeiten** erforderlich.

Mit **Wartungsverlauf als CSV herunterladen** exportierst du in der Statusansicht die vorhandenen Rücksetzungen aller aktiven Drucker in deinem Druckerzugriff. Für alle Aufgaben eines einzelnen Druckers wähle **CSV herunterladen** im aufgeklappten Druckerabschnitt. Die CSV enthält die IDs der Rücksetzung, des Druckers und der Aufgabe, die aktuellen Drucker- und Aufgabennamen sowie Zeitpunkt, Druckstunden und Notiz. Es gelten dieselben sichtbaren Aufgaben wie in der Wartungsübersicht. Die Oberfläche zeigt Standardaufgaben und Zeitangaben in der gewählten Sprache. Benutzerdefinierte Aufgabennamen und Notizen erscheinen so, wie sie eingegeben wurden.

## Wartungsintervalle nach Druckanzahl

Wähle beim Anlegen oder Bearbeiten eines Intervalls **Bestätigte Drucke**. Der Zähler beginnt mit der Einrichtung, dem Wechsel zu dieser Einheit oder dem letzten Zurücksetzen. PrintOps zählt jeden erfolgreich abgeschlossenen und eindeutig einem protokollierten Start zugeordneten Druck einmal. Wiederholte Statusmeldungen und das Löschen des Druckprotokolls ändern den Zähler nicht. Für ältere Läufe, geschätzte Abschlüsse und Vorgänge ohne zuverlässig zugeordneten Start gibt es keine Nachbuchung.

# Maintenance history

Open **Maintenance → Status**, expand a printer, and select the history icon for the task. The history shows the date, print hours, and saved note for each reset of that task. **Download CSV** exports the same history. CSV timestamps use UTC and print hours are decimal values.

Select **Reset** to enter an optional note about the maintenance performed. The counter resets after confirmation. A role with maintenance read access can view and export the history. Resetting requires maintenance update access.

From the Status tab, **Download maintenance history CSV** exports retained resets across active printers in your printer scope. To export all tasks for a single printer, expand that printer and select **Download CSV**. The report includes the reset, printer and task IDs, current printer and task names, timestamp, print hours and note. The same tasks as in the maintenance overview are included. The interface displays built-in task names and durations in the selected language. Custom task names and notes appear as entered.

## Maintenance intervals by print count

Select **Confirmed Prints** when creating or editing an interval. The counter starts when the interval is configured, changed to this unit, or last reset. PrintOps counts each successful completion with a uniquely identified recorded start once. Repeated status reports and clearing the print log leave the counter unchanged. Older runs, inferred completions, and jobs without a reliably identified start are excluded.
