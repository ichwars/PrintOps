# Filamenteinstellungen je Slot

Wähle im Slice-Dialog die Drucker-, Prozess- und Filamentprofile aus. Öffne bei einem belegten Slot **Filamenteinstellungen**, um die Düsentemperatur der normalen Schichten, die Erstschichttemperatur oder das Flussverhältnis für diesen Slice zu ändern.

Beide Temperaturen erwarten ganze Werte zwischen 165 und 360 °C. Beim Flussverhältnis entspricht 1 dem unveränderten Durchfluss. Zulässig sind Werte über 0 bis einschließlich 2. Leere Eingaben übernehmen den Wert des gewählten Profils. Die Einstellungen gelten für Bambu Studio und OrcaSlicer. Das Quellmodell und das gespeicherte Profil bleiben erhalten.

## Filament für die Stützschnittstelle hinzufügen

Öffne im Slice-Dialog ein 3MF-Projekt mit einer Bauplatte, einer Düse und einem vorhandenen Filament. Wähle den Druckertyp des ursprünglichen Projekts und aktiviere **Filament für die Stützschnittstelle hinzufügen**. Wähle für Slot 2 ein passendes Filamentprofil oder eine geladene Spule. Du kannst Farbe, Düsentemperaturen und Flussverhältnis für diesen Slot festlegen.

Die Auswahl aktiviert Stützen und verwendet Slot 2 an der Stützschnittstelle. Die Quell-3MF bleibt unverändert. PrintOps speichert das Ergebnis als eigene Datei, wenn der Slicer Slot 2 als Stützschnittstelle ausweist und dessen Verwendung für Stützen bestätigt. Der Ablauf unterstützt Projektformate von Bambu Studio 02.09.02.62 und 02.09.02.65 sowie OrcaSlicer 2.4.2 mit dem jeweils passenden Sidecar.

# Filament settings per slot

Choose the printer, process, and filament profiles in the slice dialog. Open **Filament settings** for a used slot to change the normal-layer nozzle temperature, first-layer nozzle temperature, or flow ratio for this slice.

Both temperatures accept whole values from 165 to 360 °C. A flow ratio of 1 represents unchanged flow. Enter a value above 0 and up to 2. Leave a field blank to use the selected profile value. These settings apply to Bambu Studio and OrcaSlicer. The source model and saved profiles stay intact.

## Add a filament for the support interface

Open a 3MF project with one build plate, one nozzle, and one existing filament in the Slice dialog. Select the same printer model as the source project and enable **Add filament for the support interface**. Select a compatible filament profile or a loaded spool for slot 2. You can set its color, nozzle temperatures, and flow ratio.

The option enables supports and uses slot 2 at the support interface. The source 3MF stays unchanged. PrintOps saves a separate output when the slicer reports that slot 2 was assigned to the support interface and used for supports. This workflow supports project formats from Bambu Studio 02.09.02.62 and 02.09.02.65 and OrcaSlicer 2.4.2 with the corresponding sidecar.
