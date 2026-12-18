# WP2-Abnahme der lesenden Moonraker-Beta

**Bambu-Referenz** P2S. **Moonraker-Referenz** wäre ein Single-Tool-Klipper-Drucker mit erreichbarem Moonraker; ein solches Gerät ist nicht verfügbar. Für diese Beta ist die Softwareabnahme maßgeblich: Die Softwareprobe läuft mit simuliertem P2S-Status und lokalen HTTP-Quellen. Eine physische Geräteabnahme findet nicht statt, weil kein Contributor ein Referenzgerät besitzt; eine erfasste P2S-Firmware liegt deshalb nicht vor. [#507](https://github.com/ichwars/PrintOps/issues/507)

## PrintOps-Live-Lauf am realen Gerät

Diese Anleitung bleibt für einen späteren Live-Lauf an realer Hardware gültig. Für diese Beta wird sie nicht durchgeführt. Die lesenden Softwarenachweise stehen im Abschnitt zur Probe und in den Messungen dieser Seite.

Der Lauf ergänzt den Betrieb von PrintOps im konkreten Netz. Für die Anbindung in WP3 gelten die vorhandenen Protokollbelege und die gezielten Tests der PrintOps-spezifischen Pfade.

1. Einen Betreiber, ein Zeitfenster und eine isolierte PrintOps-Testinstanz mit Zugriff auf das vorgesehene Geräte-LAN festhalten. Build-Commit, Datenbank, Standort der Messung, Druckermodell, Firmware, Klipper-/Moonraker-/API-Version und Slicer-Profil zur Messreihe erfassen. Den P2S für die Referenzmessung über seinen bestehenden lokalen Statusweg beobachten.
2. In [PrintOps die Beta aktivieren und das Gerät aufnehmen](../../docs/moonraker-beta.md#aktivieren-und-verbinden). Vorhandene Leserechte mit einem auf die beiden Referenzgeräte begrenzten Konto bestätigen. Den ersten frischen Status samt Alter, Temperaturen und Fortschritt gegen die native Oberfläche vergleichen. Im normalen 5-Sekunden-Polling muss nach spätestens zwei Intervallen ein frischer Status vorliegen.
3. Für einen bereits autorisierten, nativ gestarteten Testdruck einen eindeutigen relativen G-Code-Pfad und das Start-/Endzeitfenster festhalten. Die PrintOps-Anzeige mit `GET /server/info`, der nativen Statusanzeige und bei verfügbarer History mit `GET /server/history/list` vergleichen. `GET /printer/info` liefert die Klipper-Version. Für den Querabgleich nur Job-ID, exakten relativen Pfad, Startzeit, Endzeit und beobachteten Ende-Status erfassen. Fehlende History, `null` beim Ende oder uneindeutige Übereinstimmung als offene Evidenz markieren.
4. Einen kurzzeitigen Ausfall der **Beobachtungsstrecke** mit einem Testproxy vor Moonraker prüfen. Der Drucker bleibt eingeschaltet. Am zuvor frisch beobachteten Gerät `stale` nach einer fehlgeschlagenen Probe oder spätestens bei 15 Sekunden ohne gültiges Update und `offline` nach 30 Sekunden festhalten. Nach Entfernen der simulierten Störung Zeitpunkt der nächsten erfolgreichen Probe und beobachtete Verzögerung protokollieren. Bei wiederholten Fehlern kann der Rückversuch durch Backoff länger als zwei Pollintervalle dauern. Die zwei Intervalle gelten bei der normalen Statusabfrage.
5. Lesende Aufnahme und Statusbeobachtung bewerten. Ein eindeutiger physischer Drucklauf und seine Historie können hier beobachtet werden. Die spätere Zuordnung zu einem PrintOps-Dispatch-Versuch ist Teil von WP3/WP4.

## P2S und Moonraker parallel messen

Der Vergleich verwendet denselben PrintOps-Build, dieselbe Datenbank, Teststrecke, Gerätebelegung, Clientlast, Abfragefrequenz und Messdauer. Während beider Phasen einen fortschreitenden P2S-Auftrag beobachten. P2S-Status und P2S-Firmware vor der Messung prüfen. Die Messung ruft ausschließlich lesende PrintOps-Endpunkte ab.

1. Auf einem **separaten Host oder Container im isolierten Test-LAN** die acht HTTP-Simulatoren starten. PrintOps muss dessen Adresse erreichen können. Für die Aufnahme zunächst einen Start ohne Verzögerung wählen.

   ```bash
   read -r -p 'LAN-Adresse des Simulatorhosts: ' wp2_sim_bind
   python tools/moonraker_wp2.py simulate --bind "$wp2_sim_bind"
   ```

   Die acht Basis-Pfade `/moonraker-1` bis `/moonraker-8` auf Port 7125 über die PrintOps-Vorschau aufnehmen. Der Treiber sollte damit das Referenzgerät plus acht Simulationen sehen. Für den Lastdurchlauf den Simulator nach der Aufnahme mit denselben Adressen und `--slow-source 7 --slow-source 8 --delay 5` starten. Dies hält die beiden Antworten länger als das Lesezeitlimit des Adapters zurück.

2. In der Testinstanz einen kurzlebigen PrintOps-API-Schlüssel mit **Status lesen** und den IDs des P2S, des Moonraker-Referenzgeräts und der acht Simulatoren verwenden. Die IDs lassen sich als angemeldeter Administrator über `GET /api/v1/printers/scope-options` ermitteln. Die Befehle aus dem Projektverzeichnis mit aktiver PrintOps-Python-Umgebung ausführen. Der Schlüssel wird verdeckt an der Konsole abgefragt.

   ```bash
   read -r -p 'Basis-URL der isolierten PrintOps-Instanz: ' wp2_app_url
   read -r -p 'PrintOps-ID des P2S: ' wp2_bambu_id
   read -r -p 'PrintOps-ID der Moonraker-Referenz: ' wp2_moonraker_id
   umask 077
   ```

3. Beta in der App ausschalten und den Ausgangswert aufnehmen. Anschließend Beta einschalten, gesunden Referenzstatus prüfen und die Lastphase unter sonst gleichen Bedingungen aufnehmen. Bei fehlender physischer Moonraker-Referenz kann für einen reinen Probelauf ein neunter HTTP-Simulator deren Rolle übernehmen. Für diese Beta ist die Messung mit diesem Simulator maßgeblich; eine Geräteabnahme mit realer Hardware findet nicht statt.

   ```bash
   python tools/moonraker_wp2.py measure --url "$wp2_app_url" \
     --bambu-id "$wp2_bambu_id" > wp2-beta-off.json

   # Jetzt die Beta in der Testinstanz einschalten.
   python tools/moonraker_wp2.py measure --url "$wp2_app_url" \
     --bambu-id "$wp2_bambu_id" --moonraker-id "$wp2_moonraker_id" > wp2-beta-on.json
   ```

4. Pro Phase werden 120 Bambu-Abfragen im Abstand von einer Sekunde und deren p95, Median und Maximum erfasst. In der Lastphase werden pro Stichprobe die neun Vorschaueinträge angefragt. Für **AT-04/SC-004** gilt `p95(ein) ≤ 1,20 × p95(aus)`. In beiden Phasen muss sich der Status des P2S während des laufenden Jobs sichtbar ändern. Störungsbeginn, Frischewechsel und Wiederkehr der Moonraker-Referenz mit eigener Beobachtung festhalten. Werden Start/Ende eines P2S-Auftrags oder wechselnde Systemlast in nur einer Phase beobachtet, den Vergleich unter gleichen Bedingungen wiederholen.
   ```bash
   python - <<'PYTHON'
   import json
   from pathlib import Path

   off = json.loads(Path("wp2-beta-off.json").read_text())
   on = json.loads(Path("wp2-beta-on.json").read_text())
   base = off["bambu_status_ms"]["p95"]
   loaded = on["bambu_status_ms"]["p95"]
   print(f"p95 aus {base:.3f} ms, ein {loaded:.3f} ms, Differenz {(loaded / base - 1) * 100:+.1f} %")
   PYTHON
   ```

5. Beta wieder ausschalten, Testschlüssel widerrufen und Simulatoren beenden. Im Nachweis Phase, Stichprobenzahl, Abfrageintervall, Laufzeit, p95-Verhältnis und Frischewechsel angeben. Nur anonymisierte Messwerte in den Abnahmebericht übernehmen.

Ergänzend beide Phasen mit `--combined` und ansonsten denselben Parametern messen. Diese Variante erfasst die vollständige gemeinsame HTTP-Antwort einschließlich Bambu- und Moonraker-Zuständen. Der bisherige Bambu-Einzelstatus mit paralleler Vorschau bleibt als eigener Vergleich erhalten.

## Kamera

- Eine Administration ordnet der Moonraker-Vorschau eine eigene vollständige lokale HTTP(S)-URL für Snapshot oder MJPEG zu. **Schnappschuss** auf der Karte lädt ein Bild für genau diese gemeinsame Drucker-ID. Die Übersichten zeigen die Verfügbarkeit, Verwaltungsdaten bleiben auf berechtigte Administratoren beschränkt. Der Bambu-Kamerapfad liefert für eine Moonraker-ID 404, und der Vorschau-Kamerapfad liefert für eine Bambu-ID 404.
- Am Referenzgerät die vorhandene Kamera in der nativen Oberfläche mit dem sichtbaren Druckbett abgleichen. `GET /server/webcams/list` kann die konfigurierte Kamera samt Dienst, Aktivierung und relativem oder absolutem Pfad bestätigen. Stream und Snapshot als eigene Quelle erfassen. Die Zuordnung nach Geräte-ID sowie die Einstellungen der vorhandenen Bambu-Kamera getrennt dokumentieren.
- Zwei simulierte Kameraquellen liefern unterscheidbare Einzelbilder. Der Test prüft Auswahl, Kamera-Leserecht, Gerätescope, fehlende oder widerrufene Zugangsdaten, Zielprüfung nach geänderter DNS-Antwort und Abbruch beim Abschalten. Die automatische Beleuchtung einer Bambu-Kamera kann ein Gerät betätigen. Der lesende WP2-Statuslauf ruft daher keine Bambu-Kameraendpunkte am echten P2S auf.

## Softwareprobe

```bash
codex-test-tmp run -- python -m pytest -q -s --timeout=30 backend/tests/integration/test_moonraker_wp2.py
```

Die Probe simuliert einen P2S-Zustand und nutzt neun lokale HTTP-Quellen für Moonraker. Sie belegt sichtbaren Bambu-Fortschritt bei zwei blockierten HTTP-Abfragen, die Folge `fresh → stale → offline → fresh` sowie die Trennung der Kamerapfade per API. Die Laufzeitwerte aus der kurzen Integrationstest-Schleife dienen der Diagnose. Für die Softwareabnahme maßgeblich sind der kontrollierte AT-04-Lauf mit Simulator und die Messungen dieser Seite. Eine physische Gerätefreigabe findet nicht statt.

Die zusätzliche SQLite-Probe mit simuliertem Bambu-Status im selben Prozess
(13. Dezember 2026, 30 Stichproben je Phase bei 1 Hz) beobachtete p95 von
13,582 ms bei ausgeschalteter und 48,663 ms bei eingeschalteter Beta.
Bambu lieferte in beiden Phasen durchgängig fortschreitenden simulierten
Status. Die p95-Erhöhung von 258 % liegt in diesem Aufbau mit simuliertem Bambu
im selben Prozess über dem Grenzwert. Die Wiederholung im folgenden Abschnitt
änderte zwei Dinge zugleich: Der Simulator lief in einem eigenen Prozess, und
je Beobachtung entstand kein neuer HTTP-Client mehr. Sie lag bei +20,4 % und
damit ebenfalls knapp darüber. Beide Läufe bleiben als Messprotokoll stehen;
keiner von beiden wird durch einen günstigeren Lauf ersetzt. Den letzten Stand
mit 120 Stichproben je Phase hält die
[Wiederholung auf dem WP5-Stand](#wiederholung-auf-dem-wp5-stand) fest.
Die Variante mit zwei realen Geräten wird für diese Beta nicht durchgeführt.

## p95-Ursachenanalyse und Wiederholungsmessung

HTTPX 0.28.1 baute für jede Beobachtung einen neuen Client auf und lud
dabei das CA-Bundle synchron, auch für HTTP-Ziele. In der aktiven Phase
summierten sich 48 Aufrufe im Event-Loop auf 145,7 ms. Der Adapter
verwendet jetzt den verifizierenden TLS-Kontext mit dem regulären
Certifi-Bundle pro Prozess. Die Initialisierung der 48 Clients benötigte
danach insgesamt 0,08 ms für diesen Schritt. Zielbindung und getrennte
Verbindungen je Beobachtung erhalten die bestehende Origin-Grenze.

Ein Lauf mit gefülltem Cache und pausierten Geräteabfragen zeigte auch
bei rein parallelen Status-API-Aufrufen eine Mehrlast. Die synchrone
PBKDF2-Prüfung eines Testschlüssels benötigte im Median 3,12 ms. Sie läuft
jetzt in maximal zwei parallelen Workern. Die API liest danach den
verifizierten Schlüssel, seinen aktuellen Status und Scope erneut aus der
Datenbank. Die Regressionstests decken Widerruf sowie Verkleinerung des
Gerätescopes während der Hash-Prüfung ab.

Die Wiederholung mit jeweils 30 Abfragen pro Phase bei 1 Hz verwendet
den simulierten P2S, neun HTTP-Quellen und die ASGI-Testinstanz mit
In-Memory-SQLite. Zwei Quellen antworten absichtlich verspätet.

| Stand | p95 Beta aus | p95 Beta ein | Median Beta ein |
| --- | ---: | ---: | ---: |
| Vor der Korrektur (`29e54b227`) | 12,176 ms | 51,329 ms | 17,420 ms |
| Verifizierenden TLS-Kontext wiederverwenden | 12,458 ms | 27,252 ms | 17,345 ms |
| Zusätzlich API-Schlüsselprüfung auslagern | 14,814 ms | 27,785 ms | 14,858 ms |
| Zusätzlich Moonraker-Abfragen staffeln | 13,355 ms | 15,839 ms | 15,074 ms |

Die getrennte Messung mit dateibasiertem SQLite und 60 Stichproben
je Phase ergab nach diesen beiden Änderungen 13,560 ms aus und 27,471 ms
ein. Die Ablaufmessung in diesem Aufbau zeigte bei den Bambu-Antworten
von 26,68 und 27,57 ms jeweils sieben gleichzeitig startende
Moonraker-Abfragen. Abfragen ohne diese Welle lagen überwiegend bei 15 ms.

Der Monitor staffelt gleichzeitig fällige Hintergrundabfragen anhand der
Drucker-ID in acht Zeitfenstern mit 75 ms Abstand. Der Startversatz beträgt
höchstens 525 ms. Die Verzögerung zählt als ausstehende Abfrage und wird
beim Deaktivieren oder Ändern der Verbindung abgebrochen. Das Polling
bleibt bedarfsgesteuert und auf acht gleichzeitige Geräteabfragen begrenzt.

Im ursprünglichen Simulatoraufbau sank p95 bei aktiver Beta um 69 %.
Mit allen Korrekturen lag der Aufschlag gegenüber der ausgeschalteten
Beta bei 18,6 %. Der simulierte P2S meldete in beiden Phasen durchgehend
Fortschritt, während zwei HTTP-Quellen verzögert antworteten.

Die Wiederholung mit separatem Simulatorprozess und dateibasiertem SQLite
ergab bei ebenfalls 30 Stichproben je Phase 13,552 ms aus und 16,315 ms
ein (+20,4 %). Die Quellen 7 und 8 liefen absichtlich in den HTTP-Timeout.
Der Median lag bei 12,933 ms aus und 15,312 ms ein. Damit lag dieser
Simulatorlauf knapp über dem Grenzwert. Der zusätzliche AT-04-Live-Lauf mit P2S und physischer Moonraker-Referenz wird für diese Beta nicht durchgeführt.


## A/B mit 120 Stichproben je Phase

PrintOps `c7c129c83`, dateibasiertes SQLite, separater HTTP-Simulatorprozess.
Ein simulierter P2S und neun Moonraker-HTTP-Quellen, davon zwei mit
absichtlichem Timeout. Je Phase 120 Statusabfragen bei 1 Hz.

| Phase | Stichproben | Median | p95 | Maximum |
| --- | ---: | ---: | ---: | ---: |
| Beta aus | 120 | 12,530 ms | 13,455 ms | 19,161 ms |
| Beta ein | 120 | 15,849 ms | 25,137 ms | 48,632 ms |

Der Aufschlag von 86,8 % überschreitet das PrintOps-Latenzbudget von
20 %. Der simulierte P2S lieferte in beiden Phasen fortlaufenden
Fortschritt. Die Moonraker-Referenzsimulation blieb frisch.


### Restlatenz

Der Cache-Gegenversuch führte nach dem Aufwärmen 30 Stichproben je Phase
bei 10 Hz aus. Die Geräteabfragen waren in dieser Messstrecke pausiert,
der Status kam aus dem gefüllten Cache. Der Bambu-p95 stieg von 13,206
auf 17,030 ms (+29,0 %). Die Messung erfasste 62 Schlüsselprüfungen in
der ausgeschalteten und 93 in der eingeschalteten Phase. Darin enthalten
sind jeweils zwei Konfigurationsabfragen und bei aktiver Beta eine
abschließende Vorschauprüfung. Der Median der Hashberechnung blieb bei
3,22 bzw. 3,25 ms. Pro Stichprobe prüft der vorhandene Bambu-Statusweg
den Schlüssel für Gerätezugriff und Cloud-Zuordnung. Die Vorschau
verursacht bei aktiver Beta eine weitere Schlüsselprüfung. Der API-Pfad
trägt somit bereits bei gefülltem Cache zur Mehrlast bei.
[Bambu-Statusroute](../../backend/app/api/routes/printers_status.py) ·
[Vorschauroute](../../backend/app/api/routes/printer_previews.py)


Der instrumentierte Lauf mit 60 aktiven Stichproben bei 1 Hz bestätigte
p95 von 17,727 ms. Während keiner der zehn langsamsten Bambu-Antworten
startete eine Geräteabfrage. Eine davon überschnitt sich mit einem
Pollabschluss. Im langsamsten Fall von 23,506 ms liefen die beiden
Bambu-Schlüsselprüfungen einschließlich Wartezeit 7,772 und 4,098 ms.
Der gleichzeitig laufende Vorschauabruf dauerte 16,628 ms. Der absolute
Maximalwert aus dem 120er-Lauf trat im instrumentierten Lauf nicht erneut
auf. Die Beobachtung belegt die Konkurrenz auf dem PrintOps-API-Pfad,
die genaue Ursache dieses einzelnen Maximalwerts bleibt ungeklärt.

Als Folge der Messung wurde ein gemeinsamer Cache-Leseweg vorbereitet.
Er sollte den gespeicherten Gerätestatus mit einmaliger Autorisierung je
Anfrage und gerätebezogener Zugriffskontrolle ausliefern.

## Einmalige Schlüsselprüfung und gemeinsamer Statusabruf

Einzel- und Sammelstatus verwenden für die Cloud-Zuordnung denselben bereits geprüften Aufrufer. Der Cloud-Scope entscheidet weiterhin über den Zugriff auf die zugehörigen Cloud-Einstellungen. Benutzergebundene Schlüssel sehen in beiden Vorschauwegen nur die Schnittmenge ihres Gerätescopes und des Gerätescopes ihres Besitzers.

Die erste Wiederholung verwendet den bisherigen Einzelstatus mit einem parallelen Vorschauabruf in der aktiven Phase. Getrennter HTTP-Simulatorprozess, dateibasiertes SQLite, simulierter P2S, neun Moonraker-Quellen mit zwei absichtlichen HTTP-Timeouts, je 120 Stichproben bei 1 Hz.

| Phase | Median | p95 | Maximum |
| --- | ---: | ---: | ---: |
| Beta aus | 16,540 ms | 37,054 ms | 67,104 ms |
| Beta ein | 33,745 ms | 67,860 ms | 203,634 ms |

Der Aufschlag beträgt 83,1 %. Der P2S-Fortschritt blieb in beiden Phasen sichtbar. Die simulierte Moonraker-Referenz blieb frisch. Der Host zeigte in der Messserie erheblichen CPU-Scheduler-Druck. Die absoluten Werte sind deshalb mit dem vorherigen Lauf nur eingeschränkt vergleichbar.

Die zweite Wiederholung misst den gemeinsamen Statusabruf in beiden Phasen. Der Simulator, die Stichprobenzahl und die Timeout-Quellen entsprechen dem ersten Wiederholungslauf. Erfasst wird die Latenz der vollständigen Antwort bis einschließlich aller angeforderten Gerätezustände.

| Phase | Median | p95 | Maximum |
| --- | ---: | ---: | ---: |
| Beta aus | 39,380 ms | 84,034 ms | 129,734 ms |
| Beta ein | 33,775 ms | 71,965 ms | 97,159 ms |

Die Differenz beträgt −14,4 %. Alle 120 Antworten je Phase enthielten einen aktiven P2S-Status mit fortlaufendem Fortschritt. Der Moonraker-Referenzstatus war frisch, und die beiden Timeout-Quellen wurden als unerreichbar erkannt. Der gemeinsame Abruf liegt in diesem Lauf innerhalb des relativen 20-%-Budgets. Hoher CPU-Scheduler-Druck und schwankende Basiswerte begrenzen die Vergleichbarkeit der absoluten Werte zwischen den Läufen.

Die Gegenprobe in umgekehrter Reihenfolge misst je 30 Stichproben bei 1 Hz. Der p95 lag bei 61,665 ms ein und 207,852 ms aus. Die Mediane lagen näher beieinander, bei 30,239 ms ein und 28,201 ms aus. Alle Bambu-Stichproben lieferten laufenden Status, und die simulierte Moonraker-Referenz blieb frisch. Die Basislinie weist in beiden Wiederholungen deutliche Streuung auf. Die Ergebnisse stützen die Software-Abnahme des gemeinsamen Abrufs. Sie erlauben keine Aussage über einen absoluten Geschwindigkeitsgewinn. Am Geräte-Polling wurde in diesem Schritt nichts geändert.

Die gezielten Backend- und Berechtigungsprüfungen (47 Tests) sowie die Frontend-Prüfungen zur Druckerübersicht und Kamerawand (99 Tests) bestanden. TypeScript, ESLint für die geänderten Dateien und der Produktionsbuild mit Browser-Baseline bestanden. AT-04 am physischen Referenzpaar wird für diese Beta nicht durchgeführt.

## Wiederholung auf dem WP5-Stand

Der [WP5-Softwarelauf](wp5-software-acceptance.md#latenz-der-gemeinsamen-statusabfrage) hat bei getrennten Simulatoren und je 120 Stichproben erneut den gemeinsamen Statusabruf geprüft. Nach zusammengeführtem Datenbankabruf und isoliertem Polling lag p95 bei 34,603 ms aus und 32,173 ms ein. Eine Hardwaremessung an realen Referenzgeräten wird für diese Beta nicht durchgeführt.
