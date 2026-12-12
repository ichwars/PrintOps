# Aufgaben in der Druckwarteschlange

Der Reiter **Aufgaben** zeigt offene Druckaufträge, bei denen ein Eingreifen nötig ist. Die Liste gruppiert die Aufträge nach zugewiesenem Drucker. Aufträge für ein Druckermodell erscheinen unter diesem Modell, bis die Warteschlange einen Drucker zuweist. Mehrere Modellvarianten bleiben als gemeinsames Ziel sichtbar.

Die Liste zeigt den erfassten Wartegrund, fehlendes Filament, einen erforderlichen manuellen Start, einen deaktivierten Drucker und die ausstehende Bestätigung eines leeren Druckbetts. Drucker, die lediglich beschäftigt sind, erzeugen durch diesen Zustand keine Aufgabe. Geplante Aufträge erscheinen ab ihrem Termin.

Die Druckerüberschrift öffnet die zugehörige Druckerkarte, wenn du den Drucker sehen darfst. Dort findest du die gewohnten, für deine Rolle verfügbaren Druckeraktionen. **Bearbeiten** und **Druck starten** verwenden dieselben Berechtigungen und Prüfungen wie die Warteschlange.

## Geladenes Filament bevorzugen

Unter **Einstellungen → Drucker & Produktion → Druckprozess → Filamentpriorität** kannst du die Priorität aktivieren. Wenn mehrere aufeinanderfolgende automatische Aufträge aus demselben Konto demselben Drucker zugewiesen sind, kann die Warteschlange einen Auftrag vorziehen, dessen Filament der Drucker als geladen meldet. Das Vorziehen speichert keine neue Auftragsposition.

Nach der eingestellten Wartezeit ab Erstellung, standardmäßig 48 Stunden, behält ein Auftrag seine reguläre Reihenfolge. Batches, geplante Aufträge, manuelle Freigaben und Aufträge mit automatischer Druckerwahl begrenzen, welche Aufträge einander überholen dürfen. Vor dem Update angelegte Aufträge behalten ihre bisherige Reihenfolge. Die Prüfungen für Druckerzugriff, Platte, Material und Düse gelten weiterhin. Die Option ist zunächst ausgeschaltet und veranlasst keine zusätzlichen AMS-Lesevorgänge.
