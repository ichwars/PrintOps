# Upstream Integration Guard

PrintOps tracks Bambuddy for printer, queue, AMS, slicer, camera, cloud, and
security fixes. Bambuddy does not contain PrintOps-specific commerce domains, so
a direct upstream merge can legitimately present those files as deletions.

Before accepting an upstream integration, run:

```bash
python tools/check_printops_domain_guard.py --base main --head upstream/main
```

For a local integration branch, use:

```bash
python tools/check_printops_domain_guard.py --base origin/main --head HEAD
```

The guard fails when protected PrintOps paths are deleted. Protected areas
include:

- orders, offers, calculations, customers, and business profiles
- warehouse material, procurement, suppliers, stock reservations, and numbering
- commercial documents, document layouts, e-invoice, PDF runtime resources, and
  tax decisions
- related frontend pages, settings panels, APIs, and permanent docs

Intentional removals must be reviewed explicitly and documented in the change.
For that narrow case, run with `--allow-protected-deletions` only after the
review note explains why the deletion is correct.

## Wöchentliche Telegram-Auswahl

Der Bot holt für jeden Wochenlauf die veröffentlichten `main`-Stände von
PrintOps und Bambuddy. Die Liste beginnt nach dem jüngsten fachlich geprüften
oder erfolgreich zugestellten Bambuddy-Stand. Bei der Umstellung wurde der
fachliche Abgleich vom 20. November 2026 bis einschließlich `1aa7bce16`
berücksichtigt. Ein Testlauf oder ein abgebrochener Versand verschiebt den
Zustellstand nicht.

Der Bot überspringt bereits in PrintOps enthaltene Commits, identische Patches
und Änderungen, deren betroffene Dateien an beiden aktuellen Ständen identisch
sind. Bei abweichenden Implementierungen bleibt eine fachliche Prüfung nötig.
Die Zusammenfassung am Ende gruppiert die dauerhaften Auswahlnummern nach
Wichtig, Optional, Prüfen und Unwichtig. Der Vorschlag basiert auf Commit-Titel
und Dateipfaden.

Antworte mit einer Nummer, einer Liste oder einem geschlossenen Bereich,
zum Beispiel `7`, `2, 5, 7`, `Wichtig: 1 - 10` oder `Optional 3-16`.
Mehrere Kategorien können auf getrennten Zeilen stehen. Pro Nachricht sind
bis zu 50 verschiedene veröffentlichte Nummern möglich. Für jede ausgewählte
Änderung, auch bei `Unwichtig`, legt der Bot ein Prüf-Issue an oder verweist
auf das bestehende. Eine ausdrücklich angegebene Kategorie steht im
Issue-Titel. Durch erneute Auswahl mit anderer Kategorie lässt sie sich ändern.
