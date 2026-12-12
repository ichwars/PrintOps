# Einstellungen, Übersicht und Business / Settings, Overview, and Business

## Deutsch

### Einstellungen

- Das Sprachsymbol in der Seitenleiste und die Sprachauswahl auf der Anmeldeseite ändern die Oberfläche für den aktuellen Browser. Die Auswahl ist für alle Konten verfügbar und gilt auch nach dem Neuladen.
- **Bevorzugter Slicer** bestimmt die Materialtypen im Filamentprofil-Editor. Bambu Studio bietet beispielsweise `TPU-AMS`, OrcaSlicer unter anderem `SBS`, `PA11` und `PA12`. Ein vorhandener benutzerdefinierter oder importierter Typ bleibt im Profil sichtbar und gespeichert, wenn du den bevorzugten Slicer wechselst.
- Unter **Geräteverwaltung → Druckprozess → Temperatur- und Lüfter-Vorgaben** enthält jede Reihe drei Schnellwahlwerte. Mit Tab gelangt man von links nach rechts durch die Felder und zum Zurücksetzen-Symbol. Enter und Leertaste setzen die fokussierte Reihe auf ihre Standardwerte und lassen den Fokus auf der Aktion. Die sichtbare Bestätigung nennt die Reihe und erscheint nach jeder Aktion für wenige Sekunden. Bei mehreren Aktionen zeigt sie die zuletzt zurückgesetzte Reihe. Der Screenreader liest bei schnellen Resets jede Bestätigung in Auslösereihenfolge vor. Beim Wechsel in einen anderen Bereich endet die Anzeige und noch ausstehende Bestätigungen werden verworfen.
- **Lagerverwaltung** öffnet mit **Nummernkreise**. Eine andere Auswahl gilt für den aktuellen Besuch. Ein Direktlink kann weiterhin einen konkreten Unterbereich öffnen.
- Unter **Lagerverwaltung → Kataloge** folgen pro Zeile **Bearbeiten** und **Löschen** aufeinander. Die Tasten Enter und Leertaste aktivieren die fokussierte Aktion. Beim Abbrechen oder Speichern einer Bearbeitung kehrt der Fokus zur Aktion des Eintrags zurück, sofern der Eintrag zur aktuellen Filterung passt. Nach dem Löschen geht er zum Löschen-Symbol der nächsten oder vorherigen sichtbaren Zeile. Bei leerer Trefferliste erhält **Hinzufügen** den Fokus. Nach der Fokusrückgabe liest der Screenreader die Aktion und den geänderten oder gelöschten Eintrag vor.
- Unter **Geräteverwaltung → Geräte** sind die Felder **Bezeichnung** und **Anschaffungsdatum** im zweispaltigen Trocknerformular nebeneinander ausgerichtet.

### Übersicht und Business

- Die Übersicht beschriftet die Diagramme für Dauer, Wochentage und Druck-Tageszeit in der gewählten Sprache. Stundenwerte werden nach der lokalen Zeitzone des Browsers gruppiert. Das regionale 12- oder 24-Stunden-Format gilt bei automatischer Einstellung. Ein ausdrücklich gewähltes Zeitformat hat Vorrang.
- **Business** verwendet dieselben Zeitraumoptionen wie die Übersicht. **Gesamt** umfasst alle verfügbaren Daten. **Benutzerdefiniert** erlaubt einen Start- und Endtermin oder eine einzelne Grenze. **Anwenden** übernimmt die Auswahl für die Business-Unterseiten und den CSV-Export.
- Die Business-Karten unterhalb der oberen Kennzahlen lassen sich über ihre Griffe verschieben, über das Größensymbol vergrößern und über das Augensymbol ausblenden. Ausgeblendete Karten lassen sich oberhalb des Kartenrasters wieder einblenden. **Layout zurücksetzen** stellt auf der ausgewählten Business-Seite die ursprüngliche Reihenfolge, Größe und Sichtbarkeit wieder her. Kreis- und Ringdiagramme verwenden dieselbe Ringgröße und Linienbreite.

## English

### Settings

- Use the language icon in the sidebar or the selector on the sign-in page to set the interface language for the current browser. Any account can make this choice, and it persists after reload.
- **Preferred Slicer** controls the material types offered in the filament profile editor. Bambu Studio includes `TPU-AMS`, while OrcaSlicer includes `SBS`, `PA11` and `PA12`. An existing custom or imported type stays visible and saved in its profile when you change the preferred slicer.
- Each row in **Device management → Print process → Temperature and fan presets** contains three quick-select values. Tab moves through the inputs from left to right and then to Reset. Enter or Space restores the default values for the focused row and keeps focus on its Reset control. The visible confirmation identifies the row and appears briefly after every reset. When reset actions occur in quick succession, it shows the latest row. On quick resets, the screen reader reads each confirmation in trigger order. Leaving the section clears the visible confirmation and discards pending announcements.
- **Warehouse management** opens on **Number sequences**. A different selection applies for the current visit. A direct link can still open a specific section.
- In **Warehouse management → Catalogs**, tab from **Edit** to **Delete** in each row. Enter and Space activate the focused action. Canceling or saving an edit returns focus to the entry’s action, provided the entry still matches the active filters. After deletion, focus moves to Delete in the next or preceding visible row. If there are no matching entries, focus moves to **Add**. After focus returns, the screen reader announces the action and the updated or deleted entry.
- In **Device management → Devices**, the **Name** and **Purchase date** controls align side by side in the two-column dryer form.

### Overview and Business

- Overview localizes the labels for duration, weekdays, and print times. It groups hour values using the browser’s local time zone and labels them in the locale’s 12- or 24-hour format by default. An explicit time-format preference takes precedence.
- **Business** uses the same date options as Overview. **All Time** covers all available data. **Custom Range** accepts either or both date bounds. **Apply** sets the active range for the Business tabs and the CSV export.
- The Business cards below the top metrics have controls for reordering, resizing, and hiding. Restore hidden cards above the card grid. **Reset Layout** restores the original order, size, and visibility on the selected Business page. Pie and donut charts share a ring size and stroke width.
