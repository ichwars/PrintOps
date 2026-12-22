# OctoPrint-Beta in PrintOps

Die Lesevorschau zeigt Zustand, Temperaturen, Dateipfad und Fortschritt, soweit der lokale Host diese Daten meldet. Der Drucker erhält eine gemeinsame PrintOps-ID für Zugriffsrechte, Kamera und Warteschlange.

## Lesevorschau einrichten

1. Schalte als Administrator unter **Einstellungen → Geräteverwaltung → Geräte** die **OctoPrint-Beta** ein. Der Schalter ist ab Werk aus und wirkt sofort.
2. Wähle unter **Drucker → Drucker hinzufügen** die Anbindung **OctoPrint**. Gib die vollständige lokale HTTP(S)-Basisadresse einschließlich eines gegebenenfalls eingerichteten Proxy-Pfads ein. Die App prüft die Kompatibilitäts-API `0.1` und verlangt einen zur Statusabfrage berechtigten API-Schlüssel. Teste die Verbindung und speichere den Eintrag. Das optionale Modell lässt sich per Texteingabe suchen oder frei eintragen. Das Gerät erscheint im gemeinsamen Druckerraster.
3. Weise den Drucker in der Benutzerverwaltung den berechtigten Konten zu. Eine optionale lokale Snapshot- oder MJPEG-Kamera wird am Druckereintrag separat hinterlegt. Für ihren Abruf gelten Druckerzuweisung und Kamera-Leserecht.

**Hinweis zu HTTPS:** PrintOps prüft das Zertifikat der Geräteverbindung ausschließlich gegen den Zertifikatsspeicher des mitgelieferten Pakets certifi. Der Zertifikatsspeicher des Betriebssystems und Zertifikate aus Umgebungsvariablen bleiben unberücksichtigt. Selbstsignierte Druckerzertifikate und Zertifikate einer eigenen Zertifizierungsstelle lehnt PrintOps deshalb ab; die Vorschau meldet für dieses Gerät einen Verbindungsfehler. Für HTTPS braucht es ein Zertifikat, dem certifi vertraut, üblicherweise über einen lokalen Reverse-Proxy. Im vertrauenswürdigen lokalen Netz bleibt die unverschlüsselte HTTP-Adresse zulässig. Kamera-Snapshots und MJPEG-Bilder ruft PrintOps unabhängig davon ab und vertraut dabei dem Standard-Zertifikatsspeicher des Systems; ein Zertifikat, das nur dort hinterlegt ist, wird für die Kamera akzeptiert, für die Geräte-API aber weiterhin abgelehnt.

Beim Adresswechsel ist der API-Schlüssel erneut einzugeben. Ein Schlüssel für ein eigenes Konto oder eine eigene Anwendung erleichtert den gezielten Widerruf auf dem Host.

Die erweiterte Druckerkarte bietet [Druckerinformationen, Aktualisieren und Verbindung testen](moonraker-beta.md#gerätezugriff) im Drei-Punkte-Menü.

## Roh-G-Code vormerken

Hinterlege beim Drucker ein G-Code-Profil mit Slicer-Profilname, Druckermodell und Düsendurchmesser. Lade eine passende `.gcode`-Textdatei als Roh-G-Code in die Bibliothek. Wähle **G-Code vormerken**, den konkreten Drucker und das Material und bestätige die freie Druckplatte. Für archivierte Rohdateien steht derselbe Ablauf über **Wiederholen** zur Verfügung. Der Geräteablauf verwendet den lokalen Host-Speicher.

Für einen physischen Start braucht der konkrete Profilstand eine separate Schreibfreigabe, die ein Administrationskonto mit Gerätescope erteilt. Eine Geräteabnahme findet für diese Beta nicht statt. Die Software hat Dateiübertragung, Start, Wiederanlauf und Abschluss mit simulierten Antworten geprüft. Kontrollbefehle setzen einen zuvor beobachteten Versuch und einen frisch bestätigten lokalen Dateipfad voraus.

Die [administrative Profilfreigabe und ihr Widerruf](moonraker-beta.md#profilfreigabe-erteilen-und-widerrufen) laufen über **Drucker → Bearbeiten**. Der Widerruf hält den Abgleich bereits gestarteter und ungeklärter Aufträge aufrecht.

## Auftragsstatus und Rückkehr

Eine verlorene Startantwort reserviert den Versuch weiter. Der laufende Druck lässt sich über den gebundenen Host und den exakten versuchsspezifischen Pfad zuordnen. Bei einem bereits beobachteten Auftrag kann ein passendes authentifiziertes Ereignis abschließen. Nach einer unterbrochenen Ereignisverbindung oder einer nicht eindeutig bestätigten Socket-Anmeldung kann genau ein zeitlich passender positiver Eintrag im Dateiverlauf den Erfolg belegen. Bei Hostversionen, die den Benutzer in der Socket-Bestätigung ausblenden, bleibt dieser REST-Abgleich verfügbar. Eine fehlende oder mehrdeutige Antwort lässt den Auftrag zur Klärung offen. Ein Administrator kann ihn mit dokumentierter Beobachtung und frischem Leerlauf ohne Erfolgsbuchung schließen.

Beim Deaktivieren stoppt die Lesevorschau für diesen Provider. Bereits begonnene Versuche können im laufenden System weiter beobachtet werden. Die Vollwiederherstellung deaktiviert die Vorschau-Schalter und widerruft die Schreibfreigaben. Eine Geräteabnahme findet für diese Beta nicht statt; die Softwarenachweise und die offenen Hardwarepunkte stehen in der [Hardwarematrix](hardware-acceptance.md#weitere-beta-adapter). Der Ablauf zum Versionswechsel steht in der [Anleitung zur Rückkehr](moonraker-beta.md#auf-die-version-vor-der-beta-zurückkehren).
