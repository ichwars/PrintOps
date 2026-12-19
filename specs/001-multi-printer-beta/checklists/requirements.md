# Spec-Kit-Prüfung der Mehrdrucker-Beta

**Stand** 12. Dezember 2026 · **Prüfbereich** Spezifikation, Architektur, Datenmodell, Verträge, Arbeitspakete und Abnahme

## Anforderungsqualität

- [x] Die Nutzerszenarien beschreiben eigenständig prüfbare Ergebnisse und grenzen Beta- und Folgefunktionen ein.
- [x] Vorhandene Bambu-Installationen, optionale Authentifizierung, Datenbanktypen, Sicherungen und öffentliche Schnittstellen sind berücksichtigt.
- [x] Betriebsbereitschaft, beobachteter Start, unklarer Zustand und positiv belegtes Ende sind unterscheidbar.
- [x] Die Regeln für Scope, Zugangsdaten, Zielvalidierung, externe Pfade und gefährdete Ausnahmepfade sind prüfbar formuliert.
- [x] Fehlende Dateimetadaten, verbindliche Materialnachweise, Profilwechsel und Wiederholungsdrucke haben eigene Regeln.
- [x] Rollout, Pause neuer Aufträge, Abgleich ausstehender Läufe, Datenrückkehr und spätere stabile Freigabe haben Kriterien.

## Abgleich nach der Aufgabenplanung

| Prüfung | Ergebnis |
| --- | --- |
| Anforderungen und Arbeitspakete | 22 von 22 Anforderungen sind mindestens einer Aufgabe und einem Abnahmeszenario zugeordnet. Jede Anforderung besitzt mindestens eine direkte Aufgabe/Abnahme-Kette. |
| Erfolgskriterien | 9 von 9 Kriterien erscheinen in der Abnahmematrix. |
| Nutzerszenarien | 5 von 5 sind in den Aufgaben referenziert. |
| Aufgaben und Tests | 29 nummerierte Aufgaben in sieben Paketen und der gemeinsamen Beta-Abnahme. Alle 13 Abnahmeszenarien sind referenziert. |
| Widerspruch zwischen Lesemodus und Befehlen | Bereinigt. Beta-Einrichtung und physische Beta-Aktionen benötigen aktivierte Authentifizierung. Lesemodus, Dispatch-Freigabe und Auslauf verhalten sich getrennt. |
| Sonderfälle der Gerätezuordnung | Fehlende Endevidenz, doppelte Ereignisse, veraltete Historie, unbekannter Verbrauch und ein nativer Parallelbefehl sind ausdrücklich beschrieben. |
| Projektvorgaben | Issue-Zuordnung, Nachweise, Rechte, Schutz externer Dateien, i18n und Veröffentlichungsdokumentation sind den Arbeitspaketen zugeordnet. |

Die Prüfung betrifft die Planungsartefakte. Die Testfälle in der [Abnahmematrix](../quickstart.md) und die Aufgaben in [tasks.md](../tasks.md) werden mit der Implementierung ausgeführt. Schätzungen und Grenzwerte werden an den Simulator- und Integrationsläufen belegt; ein physisches Gerätepaar steht dafür nicht zur Verfügung.

## Gerätefreigabe: für diese Beta nicht durchgeführt

Eine physische Geräteabnahme findet nicht statt, weil kein Contributor ein Referenzgerät für Moonraker, PrusaLink oder OctoPrint besitzt. Maßgeblich ist die Softwareabnahme. Die folgenden Punkte bleiben deshalb ungeprüft und sind kein Gate dieser Beta:

- Gerät, Firmware, API-/Hostversion, Slicer und verantwortliche Testperson der jeweiligen Welle sind nicht erhoben.
- Belastbare Belege vom Gerät für Start und Ende liegen nicht vor. Die Software leitet einen Abschluss ausschließlich aus beobachteten Antworten ab; fehlt diese Evidenz, bleibt der betroffene Schreibablauf gesperrt.
- Einzelne Softwarenachweise liegen je Welle in der zugehörigen Abnahmeseite vor; vollständig abgeschlossen sind sie nicht. In der [WP5-Softwareabnahme](../wp5-software-acceptance.md) steht ein einzelner vollständiger Backend-Lauf des Zielstands aus, und T021 sowie T022 sind offen. Ein Gerätenachweis fehlt.

Schutzmaßnahmen bleiben der Beta-Schalter je Provider, der ab Werk aus ist, die administrative Profilfreigabe je Gerät, die Live-Deaktivierung und die Startprüfung vor Upload und Startfenster. Diese Prüfung deckt Pause, Fortsetzen und Abbruch nicht ab. Das Restrisiko steht in der [WP5-Softwareabnahme](../wp5-software-acceptance.md#restrisiko-ohne-geräteabnahme).
