# Brother-QL-Etikettendruck / Brother QL label printing

## Deutsch

PrintOps kann Etiketten für lokale Spulen, Spoolman-Spulen und Projekte an einen
Brother-QL-Drucker senden. Der Druck verwendet Schwarzweiß und druckt auf jeder
Rolle bis zu zehn Etiketten pro Auftrag. Beim Endlosband ist die Schnittlänge
zwischen 20 und 200 mm wählbar. Bei gestanzten Rollen gibt die Rolle die
Schnittlänge vor.

| Brother QL | Rolle | Anschluss |
| --- | --- | --- |
| QL-600 | DK-11209, 62 × 29 mm | Kleine Adressetiketten über eine bidirektionale USB-Netzwerkbrücke mit `p910nd -b` |
| QL-820NWB | DK-11201, 29 × 90 mm | Standard-Adressetiketten, TCP 9100 |
| QL-820NWB | DK-22223, 50 mm breit | Endlosband, TCP 9100 |

Aktiviere die PrintOps-Anmeldung und setze für den PrintOps-Prozess
`PRINTOPS_BROTHER_QL_ADDRESS` auf die feste private IPv4-Adresse des Druckers
oder seiner Brücke sowie `PRINTOPS_BROTHER_QL_MEDIA` auf die eingelegte Rolle
aus der Tabelle. Bei Docker Compose trägst du diese Werte in die `.env` neben
der Compose-Datei ein. Starte PrintOps nach der Änderung neu. Der PrintOps-Server
muss TCP 9100 auf dem Drucker oder der Brücke erreichen. Bei leerer Adresse oder
fehlender Rollenauswahl ist der Direktdruck deaktiviert.

Unter **Einstellungen → Lagerverwaltung → Filament** kann ein Konto mit
`settings:update` ein Testetikett drucken. In den Etikettendialogen für Spulen
braucht der Direktdruck `inventory:read` und `inventory:update`. Bei
Projektetiketten gelten `projects:read` und `projects:update`. Der gemeinsam genutzte Etikettendrucker
steht angemeldeten Konten mit Zugriff auf alle Drucker zur Verfügung. Für PDF
und PNG gelten die bisherigen Formate und Berechtigungen.

PrintOps zeigt an, wie viele Etiketten der Drucker bestätigt hat. Einige
Netzwerkverbindungen liefern keine Bestätigung. Kontrolliere in dem Fall den
Ausdruck am Drucker, bevor du den Auftrag wiederholst. Bei einem gemeldeten
abweichenden Modell, einer abweichenden Rolle oder laufendem Druck sendet
PrintOps keine Etikettendaten. Bei einer Teilbestätigung wartet PrintOps bis zum
Ende des Zeitbudgets für den laufenden Auftrag, bevor es weitere Daten sendet.

## English

PrintOps can send local inventory, Spoolman and project labels to a Brother QL
printer. It prints in monochrome and accepts up to ten labels per job. On
continuous rolls, choose a cut length between 20 and 200 mm. Die-cut rolls
use the length of the loaded media.

| Brother QL | Roll | Connection |
| --- | --- | --- |
| QL-600 | DK-11209, 62 × 29 mm | Small address labels via a bidirectional USB-to-network bridge running `p910nd -b` |
| QL-820NWB | DK-11201, 29 × 90 mm | Standard address labels, TCP 9100 |
| QL-820NWB | DK-22223, 50 mm wide | Continuous tape, TCP 9100 |

Enable PrintOps sign-in and set `PRINTOPS_BROTHER_QL_ADDRESS` in the PrintOps
process environment to the static private IPv4 address of the printer or bridge.
Set `PRINTOPS_BROTHER_QL_MEDIA` to the loaded roll from the table. With Docker
Compose, put these values in the `.env` beside the Compose file. Restart PrintOps
after changing the settings. The PrintOps server must be able to reach TCP
port 9100 on the printer or bridge. An empty address or roll setting disables
direct printing.

Under **Settings → Warehouse & Material → Filament**, a user with
`settings:update` can print a test label. Spool label dialogs require
`inventory:read` and `inventory:update` for direct printing. Project labels
require `projects:read` and `projects:update`. The shared label printer is
available to signed-in users with access to all printers. PDF and PNG exports
use the existing templates and permissions.

PrintOps displays how many labels the printer confirmed. Some network setups
provide no confirmation. Check the physical output before retrying. PrintOps
withholds label data if the printer reports another model, a different roll or
an active print. If confirmation is partial, PrintOps waits for the current
job's time budget before sending more data.

[Bambuddy QL-600 and DK-11209](https://github.com/maziggy/bambuddy/pull/3937) ·
[Bambuddy QL-820NWB and DK-11201](https://github.com/maziggy/bambuddy/pull/3833) ·
[Bambuddy QL-820NWB and continuous DK-22223](https://github.com/maziggy/bambuddy/pull/3630)
