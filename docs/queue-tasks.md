# Aufgaben in der Druckwarteschlange

Der Reiter **Aufgaben** zeigt offene Druckaufträge, bei denen ein Eingreifen nötig ist. Die Liste gruppiert die Aufträge nach zugewiesenem Drucker. Aufträge für ein Druckermodell erscheinen unter diesem Modell, bis die Warteschlange einen Drucker zuweist. Mehrere Modellvarianten bleiben als gemeinsames Ziel sichtbar.

Die Liste zeigt den erfassten Wartegrund, fehlendes Filament, einen erforderlichen manuellen Start, einen deaktivierten Drucker und die ausstehende Bestätigung eines leeren Druckbetts. Drucker, die lediglich beschäftigt sind, erzeugen durch diesen Zustand keine Aufgabe. Geplante Aufträge erscheinen ab ihrem Termin.

Die Druckerüberschrift öffnet die zugehörige Druckerkarte, wenn du den Drucker sehen darfst. Dort findest du die gewohnten, für deine Rolle verfügbaren Druckeraktionen. **Bearbeiten** und **Druck starten** verwenden dieselben Berechtigungen und Prüfungen wie die Warteschlange.

## Geladenes Filament bevorzugen

Unter **Einstellungen → Drucker & Produktion → Druckprozess → Filamentpriorität** kannst du die Priorität aktivieren. Wenn mehrere aufeinanderfolgende automatische Aufträge aus demselben Konto demselben Drucker zugewiesen sind, kann die Warteschlange einen Auftrag vorziehen, dessen Filament der Drucker als geladen meldet. Das Vorziehen speichert keine neue Auftragsposition.

Bei automatischer Druckerwahl gilt die Option auch für aufeinanderfolgende Aufträge desselben Kontos für dasselbe konkrete Einzeldüsenmodell am selben Standort, wenn für das Konto genau ein aktiver Drucker dieses Modells am Standort zur Auswahl steht. Der Drucker muss verfügbar sein. PrintOps prüft die Düse, die aktuell gemeldete AMS-Belegung samt Material und Farbe sowie die verfügbare Restmenge. Bei mehreren zur Auswahl stehenden Druckern bleiben die reguläre Auftragsreihenfolge und die Druckerwahl nach Auslastung und Verschleiß erhalten. Das gilt auch bei fehlenden Angaben, ausgeschalteten Filamentwarnungen, einer Materialfreigabe für das Auftragskonto oder wenn die kürzesten Druckaufträge zuerst ausgeführt werden.

Nach der eingestellten Wartezeit ab Erstellung, standardmäßig 48 Stunden, behält ein Auftrag seine reguläre Reihenfolge. Batches, geplante Aufträge und manuelle Freigaben begrenzen, welche Aufträge einander überholen dürfen. Vor dem Update angelegte Aufträge behalten ihre bisherige Reihenfolge. Die Prüfungen für Druckerzugriff, Platte, Material und Düse gelten weiterhin. Die Option ist zunächst ausgeschaltet und veranlasst keine zusätzlichen AMS-Lesevorgänge.

## Materialfreigabe pro Benutzergruppe

In der Gruppenverwaltung kannst du die von einem bekannten Konto über PrintOps gestarteten Druckaufträge auf eine Liste von Materialtypen beschränken. Die Regel ist pro Gruppe zunächst ausgeschaltet. Bei mehreren aktiven Regeln gelten die ausdrücklich freigegebenen Typen aus diesen Gruppen. Eine aktive, leere Liste gibt kein Material frei. Trage die Materialtypen so ein, wie sie in der Druckdatei und am Drucker gemeldet werden. Groß- und Kleinschreibung spielen beim Vergleich keine Rolle.

PrintOps prüft die gewählte Platte und das tatsächlich für den Start zugeordnete Material. Fehlende oder widersprüchliche Materialdaten halten den Auftrag zur Prüfung an. Die Bestätigung einer zu kleinen Restmenge gilt weiterhin nur für die entsprechende Druckprüfung. Der Geltungsbereich ist der von PrintOps gesteuerte Start mit bekanntem Auftragskonto. Über den VP-Proxy übertragene Starts, Aufträge ohne bekannten Kontobezug und bereits laufende Drucke liegen außerhalb dieser Regel.

Die Freigabe erfordert einen aktuellen Bericht der laufenden Druckerverbindung mit Materialtyp und belegter Zuführung. Zusammengeführte Altdaten reichen für die Freigabe nicht aus. Bei externen Zuführungen ohne ausdrückliche Belegungsmeldung bleibt der Auftrag wartend. Die Geräteabnahme der unterstützten Firmware- und AMS-Kombinationen steht aus.
