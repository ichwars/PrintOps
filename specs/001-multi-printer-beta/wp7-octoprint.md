# WP7 · OctoPrint-Integration

## Umsetzung

Die separat aktivierbare Lesevorschau nutzt Geräte- und Kamerarechte, verschlüsselten Schlüssel und verbindlich geprüfte LAN-Adresse. Die gemeinsame Übersicht liest die drei Aktivierungen in einer Anfrage. Kompatibilitäts- und Serverversion werden in der Verbindungsprobe geprüft.

Die Bibliothek und die Archivwiederholung können Roh-G-Code für den lokal konfigurierten Host vormerken. Der reservierte Versuch bindet Host, Drucker, Profil, Quell-Hash und den vollständigen relativen Pfad in `local`. PrintOps lädt ohne Autostart hoch und liest die Bytes vor dem einzigen, im Voraus gespeicherten Start zurück. Eine unklare Antwort lässt die Reservierung bestehen. Gleichnamige Dateien in anderen Ordnern oder auf der SD-Karte können den Versuch weder übernehmen noch bedienen.

Ein passendes Ereignis von der authentifizierten Verbindung zum konfigurierten Host kann einen zuvor vom selben Drucker beobachteten Versuch abschließen. Die Ereignisverbindung läuft unabhängig von der gemeinsamen Statusabfrage und verwendet dieselbe gebundene Netzwerkadresse. Verlust oder Widerruf der Sitzung lassen die REST-Beobachtung weiterlaufen. Sie kann genau einen zeitlich passenden positiven Dateiverlaufsbeleg abschließen. Leerlauf, eine fehlende Antwort und ein negativer Zähler allein lassen den Versuch offen. Queue, Archiv und Drucklog werden beim belegten Ende zusammen aktualisiert.

## Abnahme

- Gezielt bestanden 57 Backend-Tests mit vier Übersprüngen auf SQLite sowie 58 mit drei Übersprüngen auf PostgreSQL 16. Geprüft sind die drei integrierten Provider, Rechte, Restore, Dateibytes, verlorene Startantwort, Neustart und der deduplizierte Abschluss. Ein lokaler WebSocket-Test prüft den realen Verbindungsaufbau mit gebundener Adresse, Anmeldebestätigung, fremder Herkunft, abweichendem Pfad und Sitzungswiderruf. Hostversionen, die den Benutzernamen aus der Socket-Bestätigung entfernen, nutzen weiter den REST-Abgleich.
- Im Frontend bestanden sieben gezielte Tests, die Parität aller zwölf Sprachkataloge, TypeScript, Lint der geänderten Module und der Produktionsbuild. Im Chromium-Produktionsbuild bei 1.280 und 390 Pixel Breite ließen sich Status und Verbindungsformular mit simulierten Antworten ohne horizontales Überlaufen bedienen. Ruff, Backend-Typprüfung, Quellgrößenlimit, Abhängigkeitsgrenzen und Spec-Kit-Prüfung bestanden.
- Nicht geprüft sind, weil für diese Beta keine Geräteabnahme stattfindet, ein Referenzhost, die physische Firmware- und Profilkombination, das Verhalten von Rollen und Push über den gewählten lokalen Proxy und getrennte reale Drucker. Maßgeblich sind die Softwarenachweise oben. Die Lesevorschau lässt sich unabhängig aktivieren. Gerätegebundener Start erfordert die separate Profilfreigabe.

## WP7-Volltest und Parallelbetrieb

Der Backend-Volltest vom 13. Dezember 2026 lief auf `1abcd7049` in einem netzlosen Container. Insgesamt bestanden 14.056 Tests, 52 wurden übersprungen. Der Container endete mit Status 0. Das Archivmodul lief in einem eigenen Prozess und bestand alle fünf Fälle. Damit bleibt der in der [WP6-Abnahme](wp6-prusalink.md#software--und-geräteabnahme) reproduzierte Scheduler-Testzustand vom Archivmodul getrennt. Die übrigen 14.051 bestandenen Tests und 52 Übersprünge liefen mit vier Workern und `--dist=loadscope` in 12:42 Minuten. Beide Abschnitte decken zusammen die vollständige Backend-Suite ab.

Der Parallelversuch auf `1abcd7049` verwendete drei getrennte HTTP-Simulatorprozesse, dateibasiertes SQLite, einen simulierten P2S und denselben gebündelten Statusendpunkt in beiden Phasen. In beiden Phasen wurden je 120 Stichproben bei 1 Hz erfasst. Der P2S meldete in allen 240 Antworten laufenden Druck und wechselnden Fortschritt. In der aktiven Phase waren alle drei Vorschauen in allen 120 Antworten frisch und lieferten ihre eigenen Temperaturen, Dateipfade und Fortschritte.

| Phase | Median | p95 | Maximum |
| --- | ---: | ---: | ---: |
| Drei Betas aus | 12,826 ms | 17,306 ms | 24,589 ms |
| Drei Betas ein | 13,493 ms | 16,621 ms | 17,513 ms |

Der p95 lag in diesem Simulatorlauf 4,0 % niedriger. App und Adapter liefen in einer isolierten Testumgebung auf demselben Host wie der Backend-Volltest. Die Messung umfasst drei synthetische Quellen und den gebündelten Übersichts-Endpunkt. Sie ist eine eigene Drei-Provider-Messung und nicht AT-04, das laut [Prüfmatrix](quickstart.md#abnahmematrix) einen simulierten Bambu und acht HTTP-Simulatoren vorsieht. Eine Geräteabnahme findet für diese Beta nicht statt.

Ein Timeout bei Moonraker und je ein HTTP-503-Ausfall bei PrusaLink und OctoPrint wurden anschließend einzeln ausgelöst. Die betroffene Vorschau wurde jeweils als veraltet ausgewiesen und erholte sich. Die beiden anderen Adapter lieferten währenddessen frische Werte und führten weitere Geräteabfragen aus. Vom Beginn der Störung bis zur erneuten frischen Anzeige vergingen rund 14,1 s, 6,9 s beziehungsweise 11,2 s. Alle drei Betaschalter wurden einzeln aus- und wieder eingeschaltet. Jeweils nur der betroffene Adapter verschwand aus der Übersicht.

Drei gleichnamige Quelldateien mit unterschiedlichem Inhalt wurden überlappend an je ein Simulatorziel übertragen. Der Prozess für OctoPrint verwarf die Startantwort. PrintOps hielt die Reservierung und lehnte einen erneuten Start ab. Eine neue Geräteverbindung konnte die drei laufenden Aufträge und später ihre individuellen Endbelege zuordnen. Jeder Simulator erhielt genau einen Upload und einen Start. In der Queue entstanden drei Abschlüsse und drei zugehörige Drucklog-Einträge. Eine erneute Abfrage erzeugte keinen weiteren Eintrag. Der Lauf nutzte die REST-Endbelege. Der physische Parallelbetrieb sowie Push am Referenzhost werden für diese Beta nicht geprüft, weil kein Referenzhost verfügbar ist.

[Geräteabnahme und Rollout](rollout.md) · [Bedienungsanleitung](../../docs/octoprint-beta.md) · [Hardwarematrix](../../docs/hardware-acceptance.md#weitere-beta-adapter) · [Prüfszenarien](quickstart.md#abnahmematrix)
