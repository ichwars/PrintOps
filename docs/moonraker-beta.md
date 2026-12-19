# Moonraker-Beta in PrintOps

Die Vorschau zeigt lokale Klipper-Drucker in der Druckerübersicht an. Sie umfasst Verbindungszustand, Temperaturen, Druckfortschritt und den Zeitpunkt der letzten Beobachtung. Roh-G-Code lässt sich in PrintOps speichern und für ein konkretes Gerät vormerken. Bis zur Freigabe des Geräteprofils starten und bedienen Nutzer den Druck am Gerät oder in dessen vorhandener Oberfläche.

## Aktivieren und verbinden

1. PrintOps-Authentifizierung einschalten. Als Administrator unter **Einstellungen → Geräteverwaltung → Geräte** den Schalter **Moonraker-Beta aktivieren** einschalten. Der Schalter ist standardmäßig ausgeschaltet und wirkt sofort.
2. Auf **Drucker → Drucker hinzufügen** die Anbindung **Moonraker** wählen und die Verbindung testen. Trage die lokale HTTP(S)-Adresse von Moonraker ein. Der native HTTP-Port ist häufig 7125. Ein lokaler Reverse-Proxy mit HTTPS und festem Pfad ist ebenfalls möglich. Wenn Moonraker einen API-Schlüssel verlangt, trage ihn im separaten Formularfeld ein. Das optionale Modell lässt sich per Texteingabe suchen oder frei eintragen. Das Gerät erscheint im gemeinsamen Druckerraster.
3. Bei sichtbarem Status die Angaben mit der Geräteoberfläche vergleichen. Ein erreichbarer Moonraker-Server kann einen noch nicht betriebsbereiten Klipper melden.

**Hinweis zu HTTPS:** PrintOps prüft das Zertifikat der Geräteverbindung ausschließlich gegen den Zertifikatsspeicher des mitgelieferten Pakets certifi. Der Zertifikatsspeicher des Betriebssystems und Zertifikate aus Umgebungsvariablen bleiben unberücksichtigt. Selbstsignierte Druckerzertifikate und Zertifikate einer eigenen Zertifizierungsstelle lehnt PrintOps deshalb ab; die Vorschau meldet für dieses Gerät einen Verbindungsfehler. Für HTTPS braucht es ein Zertifikat, dem certifi vertraut, üblicherweise über einen lokalen Reverse-Proxy. Im vertrauenswürdigen lokalen Netz bleibt die unverschlüsselte HTTP-Adresse zulässig. Kamera-Snapshots und MJPEG-Bilder ruft PrintOps unabhängig davon ab und vertraut dabei dem Standard-Zertifikatsspeicher des Systems; ein Zertifikat, das nur dort hinterlegt ist, wird für die Kamera akzeptiert, für die Geräte-API aber weiterhin abgelehnt.

Geräte erhalten eine feste PrintOps-Drucker-ID. Beim Upgrade werden bestehende Einträge aus der ersten Vorschau automatisch in die gemeinsame ID-Vergabe übernommen.

## Gerätezugriff

Administratoren verwalten die Verbindung. Benutzer mit Drucker-Leserecht sehen die Vorschau für die ihnen zugewiesenen Geräte. In der Benutzerverwaltung stehen Moonraker-Geräte bei **Druckerzugriff** zur Auswahl. API-Schlüssel benötigen die Berechtigung zum Lesen des Status und Zugriff auf die gleiche Drucker-ID. Bei eingeschränkten Konten führt ein Statusabruf für ein fremdes Gerät zu einem nicht gefundenen Gerät. Die Verbindungsadresse und die Information zum hinterlegten Schlüssel sind Verwaltungsdaten.

Öffne in der erweiterten Druckerkarte das Drei-Punkte-Menü. **Druckerinformationen** zeigt unter anderem Anbindung und letzten Status. **Aktualisieren** fragt den Status des ausgewählten Druckers neu ab. Administratoren mit Gerätezugriff können über **Verbindung testen** die gespeicherte Anbindung prüfen. Die erneute Eingabe des API-Schlüssels entfällt.

## Kamera

Unter **Drucker → Aktionen → Bearbeiten** am jeweiligen Drucker kann ein Administrator eine separate **Kamera-URL** und die Quelle **HTTP-Snapshot** oder **MJPEG-Stream** hinterlegen. Verwende eine vollständige lokale HTTP(S)-Adresse, etwa `http://kamera.lan/webcam/?action=snapshot`. Leere das Feld und speichere, um die Quelle zu entfernen.

Konten mit Kamera-Leserecht und Zugriff auf den Drucker öffnen über **Schnappschuss** auf der Karte ein Kamerabild. Bei MJPEG liest PrintOps dafür ein einzelnes Bild aus dem Stream. Die Karte fragt neue Bilder beim Öffnen oder bei **Schnappschuss aktualisieren** ab. Die URL sehen berechtigte Administratoren im Bearbeitungsformular. Kamera und Drucker haben getrennte Verbindungen. Der gespeicherte Moonraker-API-Schlüssel bleibt am Druckerziel. Für Kameras mit eigener Zugriffskontrolle kann ein separat konfigurierter lokaler Reverse-Proxy die Quelle bereitstellen.

## Roher G-Code in der Bibliothek

Bei aktiver Beta können angemeldete Konten mit Upload-Recht einzelne `.gcode`-Dateien in die von PrintOps verwaltete Bibliothek aufnehmen. Wähle im Upload-Dialog **Rohen G-Code für die Drucker-Beta speichern**. PrintOps prüft Textformat und Dateigröße bis 64 MiB und speichert die Originalbytes mit SHA-256. Angaben zu Profil, Düse und Material stammen aus der Datei und hängen vom Slicer ab.

Ein Administrator hinterlegt im Bearbeitungsbereich des Vorschaugeräts ein **G-Code-Profil** mit Slicer-Profilname, Druckermodell und Düsendurchmesser. Konten mit Queue-Recht können die Datei in ihren **Dateidetails → G-Code vormerken** an einen freigegebenen Drucker binden. Dazu Material angeben und die freie Druckplatte bestätigen. Bei fehlenden Slicer-Angaben braucht das bestätigende Konto zusätzlich das Änderungsrecht für das Gerät.

Die Queue zeigt vorgemerkte Rohdateien und das gebundene Ziel. Im Archiv und für Läufe mit archivierter Rohdatei im Queue-Verlauf öffnet Wiederholen erneut die Geräte-, Material- und Plattenauswahl. Der Start über die normale Queue bleibt gesperrt; nach der Profilfreigabe startet ausschließlich der Beta-Pfad je Gerät. Die herkömmliche Druckwarteschlange und der Direktdruck nehmen weiterhin geslicte 3MF-Dateien.

## Profilfreigabe erteilen und widerrufen

Nach Prüfung der konkreten Kombination aus Gerät, Firmware und Slicer-Profil öffnet ein Administrationskonto mit Zugriff auf den Drucker **Drucker → Bearbeiten** und bestätigt **Profil freigeben**. Die Freigabe gilt für den gespeicherten Profilstand. Änderungen an Profil, Ziel oder Zugangsdaten sowie ein Vollrestore setzen sie zurück. Eine formale Geräteabnahme ist dafür nicht vorgesehen.

**Profilfreigabe widerrufen** sperrt neue Starts; Fortsetzen verlangt wieder eine Freigabe, Pause und Abbruch bleiben möglich. Die Warteschlange gleicht bereits gestartete und ungeklärte Aufträge weiter mit demselben Gerät ab, auch nach einem Vollrestore. Der Restore verlangt lediglich für neue Starts eine erneute Freigabe des gespeicherten Profils.

## Auftragsstatus und Klärung

Bei freigegebenen Geräteprofilen unterscheidet die Queue zwischen der Annahme der Startanfrage, einem beobachteten Druck und einem unklaren Versuch. Ein unklarer Versuch blockiert weitere Starts an diesem Gerät. Ein berechtigter Administrator kann ihn mit einer dokumentierten Beobachtung klären, wenn PrintOps den Drucker frisch als frei erkannt hat. Die Klärung schließt den Queue-Auftrag ohne Buchung. Eine erneute Startfreigabe erfordert einen neuen oder nachweislich vor dem Start freigegebenen Versuch.

Der Geräteadapter unterstützt die Bedienung eines zuvor bestätigten Auftrags. Die schreibende Freigabe erfordert eine ausdrückliche Freigabe des konkreten Profilstands. Die sichtbaren Beta-Funktionen stehen in der [Hardwareabnahme](hardware-acceptance.md#moonraker-datei--und-auftragsbeta); eine Geräteabnahme wird für diese Beta nicht durchgeführt.

## Betrieb und Sicherung

Bei geöffneter Übersicht fragt PrintOps den Status in begrenzten Abständen ab. Veraltete Werte werden gekennzeichnet. Bei wiederholten Fehlern wächst die Wartezeit zwischen Geräteabfragen. Der beim Einrichten geprüfte LAN-Endpunkt bleibt für den jeweiligen Eintrag gebunden. Ändert sich die Adresse, speichere den Eintrag mit der neuen Zieladresse. Bei gespeichertem Schlüssel und geändertem Ziel gib den Schlüssel erneut ein oder entferne ihn ausdrücklich.

Ein API-Schlüssel wird verschlüsselt gespeichert und bei der Anzeige durch den Hinweis auf einen hinterlegten Schlüssel ersetzt. Für die Wiederherstellung dient das PrintOps-Vollbackup mit dem zugehörigen Verschlüsselungsschlüssel. Nach einer Vollwiederherstellung ist die Beta deaktiviert und Schreibfreigaben sind widerrufen. Versuche und ihre Zuordnung bleiben erhalten. Git-Backups enthalten die Geräteeinstellungen der Vorschau nicht.

Beim Abschalten stoppt PrintOps Vorschau-Statusabfragen und Verbindungsproben. Kein neuer Geräteauftrag startet. Bereits versandte Startanfragen und beobachtete Drucke können in der Warteschlange weiter abgeglichen werden, auch nach gezieltem Widerruf der Profilfreigabe im laufenden System. Gespeicherte Einträge und Gerätefreigaben bleiben verfügbar, wenn ein Administrator die Vorschau später erneut einschaltet. Eine Geräte- und Firmwareabnahme findet für diese Beta nicht statt; die Softwarenachweise stehen in der [Hardwareabnahme](hardware-acceptance.md).

## Auf die Version vor der Beta zurückkehren

1. Schalte die Beta aus. Gleiche gestartete und unklare Versuche ab. Kläre offene Aufträge und Buchungen, solange die Beta-Installation auf sie zugreifen kann.
2. Beende die Instanz und sichere ihren aktuellen Datenstand separat. Bei PostgreSQL sichere zusätzlich die Datenbank. Bewahre das Vor-Beta-Backup und den dazugehörigen Verschlüsselungsschlüssel auf.
3. Stelle das Vor-Beta-Backup in einer getrennten Datenablage beziehungsweise einer eigenen Datenbank wieder her. Starte die passende ältere PrintOps-Version mit dieser Ablage. Prüfe mindestens den Start, die Anmeldung und die vorhandenen Drucker.
4. Vergleiche Aufträge, Bestände und sonstige Änderungen seit dem Vor-Beta-Backup anhand des gesicherten Beta-Stands. Nach dem Wechsel ist der Datenstand des wiederhergestellten Sicherungszeitpunkts aktiv.
