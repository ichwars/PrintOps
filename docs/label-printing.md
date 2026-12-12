# Printing labels on a partially used sheet

Open **Print labels** from the filament inventory or material inventory and
select the items to print. Each Avery format has its own **Start position**:

- Avery L7160: positions 1–21 on A4, three columns and seven rows.
- Avery 5160: positions 1–30 on US Letter, three columns and ten rows.

Positions run left to right, then continue on the next row. For example,
position 4 is the left label in the second row. Positions before the chosen
start remain blank. The offset applies only to the first sheet; every later
sheet starts at position 1. The order of selected items and the colour-sort
option determine the order in the PDF.

Choose the matching Avery button to open the generated PDF. Print at actual
size (100%) on the matching paper format. Single-label AMS-holder and box
formats continue to start at position 1. A blank, fractional or out-of-range
sheet position disables its print button and displays a correction hint.
Opening the dialog again resets both sheet positions to 1.

Large selections scroll independently; the remaining options can also scroll
on short screens, while Close and Cancel remain available. A failed generation
retains the selection and start position for retry.

The local spool, Spoolman and material-label endpoints accept the optional
integer `start_position`, defaulting to 1. The maximum depends on `template`;
single-label formats reject values other than 1. Invalid positions return HTTP
422 before inventory data is loaded. Existing permissions still apply.

Transparent and multicolour swatches affect only the swatch itself. QR codes
retain opaque black modules and a white background on every label format.

## Custom label sheets

Open **Custom sheet** to set the paper format, label size, rows and columns,
margins and gaps. Use A4 or US Letter with labels of at least 40 × 20 mm.
The sheet diagram shows which cells will be printed on the first sheet.
The label preview shows the contents of one cell. PDF and PNG use the same
geometry. Multiple PNG sheets are downloaded as a ZIP. The maximum PNG batch
depends on the selected resolution.

Use **Save as new template** to share a layout with other inventory users.
Inventory readers can use saved layouts and print. Inventory editors can also
create, replace and delete the shared templates. Selecting a saved template
loads its geometry into the editor. Edits to that geometry apply to the current
print. Use **Save changes** to update the shared template.

## Projektetiketten / Project labels

Öffne ein Projekt und wähle **Projektetikett**. Wähle eine Standardgröße oder
**Eigener Etikettenbogen**, gib die gewünschte Etikettenanzahl ein und lade
das PDF herunter. Bei Avery und benutzerdefinierten Bögen legst du die erste
freie Position fest. Das Etikett enthält den Projektnamen und einen QR-Code
zur Projektseite. Drucke das PDF in tatsächlicher Größe (100 %).

Projektnamen werden auf bis zu drei Zeilen verteilt. Die Schriften für
lateinische, griechische, kyrillische, chinesische, japanische und koreanische
Zeichen sind im PDF eingebettet. Enthält der Name Zeichen außerhalb des
Zeichenvorrats, meldet PrintOps den Fehler vor dem Export.

Open a project, choose **Project label**, select a standard size or **Custom
sheet**, enter the number of copies and download the PDF. For Avery and custom
sheets, set the first unused position. The label contains the project name
and a QR code for its project page. Print the PDF at actual size (100%).

Project names wrap across up to three lines. Fonts for Latin, Greek, Cyrillic,
Chinese, Japanese and Korean characters are embedded in the PDF. PrintOps
reports unsupported characters before generating it.

The offline CJK fallback files ship with PrintOps. The Apache 2.0 Droid Sans
Fallback file adds 4,033,420 bytes, and the SIL OFL Noto Sans KR Hangul file adds
2,407,160 bytes. PDFs embed the font subsets used for the printed names. The
font files and accompanying licence texts are taken from the pinned
[Bambuddy font commit](https://github.com/maziggy/bambuddy/commit/c19a90ff391dc6bad352691b7183e09911022f37).

## Scan and assign spools

Use **Scan spool label** in the filament inventory, SpoolBuddy inventory or
the AMS assignment dialog. Select an existing storage location or AMS slot,
then read the label with the camera, a photo or the label link. Confirm the
spool and destination shown in the dialog. A browser camera requires permission
and a secure context. A photo or pasted link can be used when the camera is
unavailable. When the quick pass misses a small QR code, the photo scanner
tries again at a higher resolution within a 4096-pixel long edge.

New PrintOps labels carry the inventory type. Older PrintOps labels are
resolved in the active inventory. Links must point to this PrintOps
installation or its configured external URL. Spoolman mode also accepts
Spoolman spool QR tags and links to the configured Spoolman instance.

A storage selection updates the spool's storage record. An AMS selection
moves the spool between slots in one database transaction, within the
operator's printer permissions. The AMS dialog shows material differences
before confirmation.
