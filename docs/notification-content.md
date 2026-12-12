# Inhalt von Benachrichtigungen

Der Kanal **Pushover** bietet im Benachrichtigungsdialog ein optionales Tonfeld.
Die Liste enthält die integrierten Töne. Eigene Töne können mit dem Namen aus dem
Pushover-Konto eingegeben werden. Ein leeres Feld verwendet den Gerätestandard,
`none` schaltet den Ton für diesen Kanal aus. **Konfiguration testen** nutzt die
aktuelle Auswahl im Dialog.

Sind Kamerabilder für einen Kanal aktiviert, lässt sich die Bildbeilage pro
Ereignis abschalten. Beim Abschalten werden sowohl die Bilddatei als auch ein
automatisch erzeugter Bildlink aus der Benachrichtigung entfernt.

Vorlagen für Start, Abschluss, Fehler und Abbruch können den Platzhalter
`{submitted_by}` verwenden. Er zeigt den Namen des gespeicherten aktiven
Kontos, wenn der Drucklauf eine eindeutige Zuordnung hat. Die persönliche
E-Mail-Zustellung verwendet die E-Mail-Adresse des jeweiligen Kontos.

Bei aktivierter Anmeldung kann ein Administrator einen generischen JSON-Webhook
für das Feld `submitted_by_email` freigeben. Die Option ist je Kanal zunächst
ausgeschaltet. Freigabe und Änderungen am Ziel sind Administratoren vorbehalten.
Die Adresse wird nur beim Start, Abschluss, Fehler oder Abbruch eines Drucks
mit aktivem zugeordnetem Konto übertragen. Vorlagen, Verlauf und Digest
enthalten das Feld nicht.

## Notification content

The **Pushover** channel offers an optional sound field. It suggests built-in
sounds and accepts custom sound names from the Pushover account. An empty field
uses the device default. Enter `none` for silent notifications. **Test
Configuration** uses the selection currently shown in the dialog.

When a channel has camera attachments enabled, deselect any event to send
it without the image and its generated link.

Start, completion, failure and cancellation templates can use
`{submitted_by}` for the recorded active account. Personal email delivery
uses the recipient address of that account.

With authentication enabled, an administrator can opt a generic JSON webhook
into the `submitted_by_email` field. The option defaults off per channel.
Administrators approve it and control changes to its destination. The address
is delivered when a print with a known active submitter starts, completes,
fails or stops. Templates, delivery history and digests omit this field.

[Pushover API documentation](https://pushover.net/api#sounds)
