# Referenz-Plugins

Vier Plugins werden mit dem Werkzeug ausgeliefert. Sie sind nicht
privilegiert: Jedes läuft als eigener Dienst, wird über `MPA_PLUGINS`
registriert, holt Bytes über den Kern (im SDK: Host) zurück und gibt Modelle über die Tür
des Kerns aus — genau der Weg, den ein Dritter nimmt. Ein Fehler auf diesem Weg
soll zuerst die Autoren treffen. Lesen Sie sie als durchgearbeitete Beispiele
zum [Contract](./contract).

| | PDF | Bild | Office | Klartext |
| --- | --- | --- | --- | --- |
| Python-Paket | `python/pdf-plugin` (`mpa_pdf_plugin`) | `python/image-plugin` (`mpa_image_plugin`) | `python/office-plugin` (`mpa_office_plugin`) | `python/plaintext-plugin` (`mpa_plaintext_plugin`) |
| UI-Paket | `js/pdf-plugin-ui` | `js/image-plugin-ui` | `js/office-plugin-ui` | `js/plaintext-plugin-ui` |
| Dienst | `mpa_pdf_plugin.service:app` | `mpa_image_plugin.service:app` | `mpa_office_plugin.service:app` | `mpa_plaintext_plugin.service:app` (Port 8095) |
| Helper | — | — | `convert` (`python/office-convert`) | — |
| Gibt ein Modell aus | ja (`transcribe`, `blocks_vlm`) | nein | nein | nein |

## PDF-Plugin

**Beansprucht** `application/pdf` (`.pdf`), `subdivides="mpa/page"`.

Der Seitentyp wird voll ausgeschrieben, `mpa/page` — die eine Ausnahme von
„eigene Typen tragen den Namensraum des Plugins": Der Name steht in Zitaten,
die schon herausgegeben wurden, und ein Name, den ein Zitat trägt, lässt sich
nicht mehr ändern. Die Engine erklärt deshalb den Typ (Locator `page_no`,
Bezeichnung „S. 7") und markiert ihn als einen, den sie nicht selbst erzeugt;
erzeugt wird er vom PDF-Plugin.

**Inhaltstypen**

| Typ | Elternteil | Locator | Anmerkung |
| --- | --- | --- | --- |
| `mpa/page` | Datei | `page_no` | von der Engine erklärt, `visual="drawn"`, `described=False` (gezeichnet, um gelesen zu werden, nicht um beschrieben zu werden) |
| `pdf/figure` | Seite | `page_no`, `x0`, `y0`, `x1`, `y1` | ein Ausschnitt, `visual="drawn"`: auf Anfrage berechnet, nie aufbewahrt |
| `pdf/block` | Seite | das Rechteck plus `kind` | ein Layoutblock; nicht indexiert, nicht zitierbar, kein Bild |

**Nodes** (jeder mit eigener `version=` gepinnt)

| Node | Eingang → Ausgang | Ports | Was er tut |
| --- | --- | --- | --- |
| `pdf:extract` | Datei → Seite | `out`, `empty`, `error` | Ein Item je Seite mit dem Text der Textebene (`text=True`). Ein Scan verlässt den Node über `empty` mit leeren Seiten, damit ein OCR-Zweig sie lesen kann |
| `pdf:route` | Datei | `text`, `scan`, `error` | Weiche: Textebene oder Scan? |
| `pdf:layout_route` | Seite | `native`, `vlm`, `error` | Weiche je Seite: Taugt die eigene Textebene der Seite? Ein brauchbarer Textlayer kostet kein Modell |
| `pdf:gate` | Seite | `has_graphics`, `text_only`, `error` | Hat die Seite Grafik, die sich auszuschneiden lohnt? |
| `pdf:figures` | Seite → Abbildung | `out`, `empty`, `error` | Schneidet Abbildungen aus einer Seite |
| `pdf:transcribe` | Seite | `out`, `error` | Liest eine Seite mit einem Sehmodell (`model_param`, `text=True`) |
| `pdf:searchable` | Datei | `out`, `skipped`, `error` | Macht aus einem Scan per OCR ein durchsuchbares PDF, aufgezeichnet als Rendition `searchable`; `requires="tesseract"`; meldet Fortschritt je Seite |
| `pdf:blocks` | Seite → Block | `out`, `empty`, `error` | Layoutblöcke aus der Textebene |
| `pdf:blocks_ocr` | Seite → Block | `out`, `weak`, `empty`, `error` | Blöcke mit Tesseract: aus der durchsuchbaren Kopie, wo es eine gibt (`step.rendition_path`), sonst mit eigener Erkennung; `weak` für eine Tabelle oder Bruchstücke, damit ein stärkerer Leser übernehmen kann |
| `pdf:blocks_vlm` | Seite → Block | `out`, `empty`, `error` | Blöcke mit einem Dokument-VLM (in der Standardeinrichtung PaddleOCR-VL), über die Modelltür des Kerns |

**Text, wie seine Glyphen ihn zeigen** (`glyphs.py`, seit 2026-12-10). Die
Textebene ist eine Liste von Glyphen, jede mit Schrift und Kasten, und drei
Dinge, die ein Leser sieht, stehen nicht in den Zeichen, die sie kodiert.
pdfTeX mit der alten Schriftkodierung zeichnet ü als freistehendes ¨, das über
ein u zurückgerückt ist (`K¨uhl`), ein akzentuiertes i auf ein punktloses ı und
eine Cedille hinter ihren Buchstaben. Ein Akzent, dessen Kasten größtenteils
über dem Kasten eines benachbarten Buchstabens liegt, geht in diesen Buchstaben
ein; dasselbe ´ neben einem Buchstaben (`t´s`, `γ´`) bleibt also, was es ist.
Eine Glyphe einer Symbol- oder Wingdings-Schrift wird über die Tabelle dieser
Schrift gelesen (`mpa_plugin_sdk.glyphs`): Aus `s` oder U+F073 wird σ, aus `£`
wird ≤; was PDFium schon dekodiert hat (es kennt die Standard-Symbol-Schrift),
bleibt, wie es ist. Ligaturen werden als ihre Buchstaben gelesen. `extract`,
`blocks`, `figures` (Bildunterschriften) und `layout_route` lesen so; die
Schritte, die nur Zeichen zählen, nicht.

**Zeilen und Blöcke** (`textlayout.py`). Die PDF-Engine ist PDFium
(`engine.py`, über pypdfium2), und PDFium gibt die Zeichen einer Seite in der
Reihenfolge ihrer Textebene heraus, ohne Struktur. Blöcke aus Zeilen aus Spans
werden daraus nach der Regel von MuPDF gebaut, damit sich eine Seite dort
teilt, wo sie sich teilte, solange das Plugin über PyMuPDF las: Ein Zeichen
setzt die Zeile fort, wenn es auf der Grundlinie sitzt und innerhalb von 0,8
seiner Größe dort beginnt, wo das letzte endete (eine Lücke ab 0,15 ist ein
Wortabstand, ein Leerzeichen), eine neue Zeile im selben Block, wenn es bis zu
1,5 seiner Größe neben der Grundlinie liegt, ein neuer Block darüber hinaus
oder in anderer Richtung. PDFiums eigene Zeilenumbrüche und Leerzeichen werden
nicht verwendet; ein schmales Leerzeichen, das es gar nicht herausgibt, wird
aus der Lücke gelesen, die es lässt. Jeder Kasten liegt auf der Seite, wie sie
angezeigt wird, auch auf gedrehten Seiten (PyMuPDF maß deren Text auf dem
ungedrehten Papier). Eine erkannte Seite (die durchsuchbare Kopie oder eine für
`pdf:blocks_ocr` erkannte Seite) wird als Tesseracts Wörter gelesen: nur die
unsichtbaren Wörter in ihrer `GlyphLessFont`, kein Stempel, den die
Originalseite trug, jede Zeile in ihrer Höhe, und ihre Absätze dort, wo die
Lücken zwischen den Zeilen sind; Tesseract setzt jedes Wort als eigenes
Textobjekt, darum gilt dort die Regel von MuPDF nicht, dass eine eingerückte
Zeile aus einem neuen Objekt einen Absatz beginnt. Die Bilder unter den Wörtern
sind der Scan, und keines davon ist eine Abbildung, auch wenn der Scan in
Streifen oder Schichten gespeichert ist, die erst zusammen die Seite bedecken.

**Zeichnungen:** `@plugin.media` für `mpa/page` und `pdf/figure` — ein
Seitenraster oder ein Ausschnitt mit angefragter Auflösung, berechnet aus PDF
und Locator.

**Abbildungen und Tabellen** (`graphics.py`, `tables.py`). Eine Abbildung ist
ein auf der Seite platziertes Rasterbild, ein Inline-Bild eingeschlossen,
zwischen 3 % und 85 % der Seite und mindestens 24 Punkte in jeder Richtung.
Eine Tabelle ist ein gezogenes Raster: der Table-Finder von pdfplumber, mit den
Kanten und Einstellungen, die `find_tables` von PyMuPDF verwendet hat, sodass
ein Bericht dieselben Tabellen liest wie zuvor; ihre Zellen werden aus der
Textschicht von PDFium gelesen, ihr Markdown hat die Form, die `to_markdown`
ihm gab. Eine Seite ohne Vektorpfad oder ohne Zeichen wird nicht nach einer
Tabelle durchsucht. Jede Box, die einer Abbildung, einer Tabelle und einer
Bildunterschrift, liegt im Rahmen der Seite, wie sie gezeigt wird (Crop-Box,
`/Rotate`), und ebenso der daraus gezeichnete Ausschnitt; eine
Bildunterschrift ist der nummerierte Block direkt unter einer Abbildung oder
über einer Tabelle, so wie ihre Wörter laufen, und wird so auch auf einer
gedrehten Seite gefunden.

**Bereitschaft:** Fähigkeiten `decode` und `tesseract`. Jede Erkennung ist
die Kommandozeile `tesseract`, ein Prozess je Aufruf, gestartet von
`ocr_seats` und nirgends sonst (`MPA_PDF_OCR_SEATS` zugleich, Vorgabe 4, jeder
mit `OMP_THREAD_LIMIT=1`; `MPA_PDF_OCR_TIMEOUT_S` je Aufruf, Vorgabe 300,
danach wird der Prozess beendet). Ein Absturz in Tesseract beendet diesen
Prozess, nicht das Plugin. Ein Absturz wird einmal wiederholt; eine Seite, die
beide Male zum Absturz führt, gilt als Seite ohne Wörter (`pdf:blocks_ocr` →
`empty`, in der durchsuchbaren Kopie, wie sie war, ohne Wörter), und eine Seite, die mit
weniger als 16 px Kantenlänge gerendert wird, geht gar nicht erst hin. Eine
gerenderte Seite hält einen von `MPA_PDF_RENDER_SEATS` Plätzen (Vorgabe 8),
von `engine.Page.render`, bis ihr Aufrufer sie loslässt — auch während sie auf
einen OCR-Platz wartet —, also begrenzen die Plätze den Speicher eines Pods,
nicht die Zahl der Slices, die sein Service ihm schickt.

**Was eine erkannte Seite ist:** Tesseract liest die Seite in Graustufen und
schreibt nur die Wörter (`textonly_pdf`): eine unsichtbare Textebene
(Darstellungsmodus 3, `GlyphLessFont`, ein Textobjekt je Wort, auf dessen Box
gestreckt, echte Leerzeichen zwischen den Wörtern), die Pixel / dpi × 72
Punkt misst. Wo `pdf:blocks_ocr` eine Seite selbst erkennt, liegt sie über dem
Seitenbild, einem JPEG mit Qualität 85, farbig, oder grau, wo die Seite grau
ist.

**Was die durchsuchbare Kopie ist:** die Originaldatei, über deren Seiten die
Wörter gelegt sind, sonst unverändert. Jede Seite, jedes Bild, jede Schrift
und jede Annotation bleibt, wie sie war; der eigene Inhalt der Seite wird
nicht neu geschrieben, nur in `q`/`Q` gefasst; die Wörter sind ein eigenes
Formular auf der Seite, dessen Matrix die Textebene auf die Breite der Seite
streckt und um deren `/Rotate` zurückgedreht auf ihre Crop-Box legt. So
zeichnet sich die Kopie Pixel für Pixel wie das Original und ist etwa so groß
(ein Scan mit 16 Seiten: 0,96 MB, seine Kopie 1,00 MB; neu gezeichnet unter
seinen Wörtern, wie Kopien bis 2026-12-16 entstanden, waren es 2,94 MB). Text,
den ein Scan schon trägt (ein Stempel, eine getippte Kopfzeile), bleibt neben
den erkannten Wörtern, die an ihrer Schrift zu erkennen sind,
`GlyphLessFont`. Eine Seite, die Tesseract nicht lesen kann, bleibt, wie sie
war. Ein Original, das nur für seinen Eigentümer verschlüsselt ist, ergibt
eine offene Kopie; wo pypdf das Original gar nicht tragen kann (so
beschädigt, dass es nichts mehr repariert), wird jede Seite als ihr Bild unter ihren
Wörtern neu gezeichnet. Die Metadaten der Kopie sagen, wie sie gemacht wurde
(`mpa-searchable dpi=200 lang=deu ocr=tesseract-cli`), und `pdf:blocks_ocr`
liest eine Kopie nur, wenn sie so und in seiner eigenen Auflösung gemacht
wurde. Eine Kopie, die MuPDF vor 2026-12 gemacht hat, trägt kein `ocr=` und
wird neu erkannt.

**Wie die Standard-Pipeline es nutzt:** Eine vertrauenswürdige Textebene geht
direkt weiter (`native`); Scans liest zuerst Tesseract, und nur Seiten, die
Tesseract schwach oder gar nicht las, gehen an das VLM. Mehrere Lesungen einer
Seite treffen sich in einem Merge, und der Vorrang der Kante entscheidet,
welche gewinnt.

**UI:** der PDF-Leser — pdf.js mit Worker und WASM-Decodern (JBIG2,
JPEG 2000) als Assets, Suche, Zoom, der die Stelle unter dem Zeiger hält,
Fokus auf eine zitierte Stelle, Markierung der Belegsätze aus
`focus.passages`, Zitieren durch Ziehen einer Markierung und eine Frist fürs
Schweigen mit „Erneut laden" für einen Leser, der nicht vorankommt. Er liest
`rendition: "searchable"`, wo es sie gibt, damit sich auch ein gescannter
Bericht durchsuchen und markieren lässt.

Ein langer Bericht kostet, was nahe der Ansicht ist, nicht, was in der Datei
steht (`pageColumn.ts`): Jede Seite hält ihren Platz, gezeichnet wird aber nur
eine Seite innerhalb von anderthalb Ansichten, und eine jenseits von vier gibt
Canvas, Textebene und den Zustand von pdf.js zurück. Ein Paar Observer
beobachtet die ganze Spalte, die Seite auf dem Bildschirm wird durch
Bisektion gefunden, den Proxy einer Seite holt sie erst, wenn sie zum ersten
Mal nahe kommt, und den Text aller Seiten liest der Leser erst, wenn die Suche
aufgeht. Vorher behielt ein Bericht mit 2000 Seiten jede Seite, an der man
vorbeikam, und lief bei jedem Scroll-Frame die ganze Spalte ab.

## Bild-Plugin

**Beansprucht** PNG, JPEG, TIFF, BMP und GIF (`subdivides="picture"`) sowie
SVG/SVGZ (`subdivides="drawing"`).

| Typ | Locator | Anmerkung |
| --- | --- | --- |
| `image/picture` | keiner | die ganze Datei ist das Bild; keine Bezeichnung, weil es darin keine Stelle zu benennen gibt; `visual="drawn"` |
| `image/drawing` | keiner | ein SVG: die Wörter aus dem XML sind sein Text, resvg rastert es für die Sehschritte |

| Node | Eingang → Ausgang | Was er tut |
| --- | --- | --- |
| `image:extract` | Datei → Bild | Ein Item je Rasterbild. EXIF wird mit Absicht nicht gelesen |
| `image:drawing` | Datei → Zeichnung | Ein Item je SVG, mit den gefundenen Wörtern als Text (`text=True`); das Wurzelelement muss `<svg>` sein |

Je Typ ein `@plugin.media`-Zeichner. Warum `visual="drawn"` und nicht
`"file"`: Der Browser kann TIFF und BMP nicht dekodieren, und nur das Plugin
weiß, wie daraus ein PNG wird.

Rasterbilder dekodiert Pillow (ein eingebettetes Farbprofil wird über
LittleCMS nach sRGB umgerechnet, CMYK wird RGB, Transparenz kommt auf Weiß,
die erste Seite oder das erste Einzelbild ist das Bild), SVG zeichnet resvg.
Ein Verweis in einem SVG, der die eigenen Bytes der Datei verlässt
(`<image href>` auf eine URL oder einen Pfad), wird entfernt, bevor resvg das
Markup sieht; eine Zeichnung zeigt also nie eine Datei der Maschine des
Plugins. Bis 2026-12-16 war beides PyMuPDF (AGPL-3.0); beide Nodes haben ihre
Version behalten, weil das, was sie liefern, auf altem und neuem Decoder
verglichen wurde und gleich ist: Größe, Farbraum und Alpha eines Bildes werden
so gemeldet, wie MuPDF sie meldete, und eine Zeichnung ohne Größe wird weiter
auf einer US-Letter-Seite in Punkt (612 × 792) angelegt.

Das Plugin bringt **keine eigene Analyse** mit. Ein Bild ohne Wörter wird
gelesen, indem man es ansieht: Der Schritt `vision.describe` der Plattform
beschreibt jedes Item, dessen Typ ein Bild erklärt, und diese Beschreibung ist
ab der Stufe „Standard" die Lesung des Bildes. Die Aussage eines anderen über
das eigene Item anzuzeigen ist genau das, wofür der Contract da ist.

**UI:** die kleinste nützliche Plugin-UI. Sie lässt das Bild vom Plugin
zeichnen, zeigt die Beschreibung der Plattform darunter und bietet einen
Knopf „Zitieren" (`cite`). Ohne Locator gibt es kein Scrollziel und keine
erfundene „S. 1" in einem Zitat. Solange `image:extract` nicht gelaufen ist,
zeigt sie die Datei selbst mit einer Zeile, die sagt, was noch aussteht —
Ablegen und Analysieren sind zweierlei.

## Office-Plugin

**Beansprucht** sieben Dateitypen in drei Familien:

| Familie | Endungen (je ein Dateityp) | Zerfällt in |
| --- | --- | --- |
| Word: Dokument, Dokument mit Makros, Word 97–2003 | `.docx`, `.docm`, `.doc` | `office/section` |
| PowerPoint: Präsentation, PowerPoint 97–2003 | `.pptx`, `.ppt` | `office/slide` |
| Excel: Arbeitsmappe, Excel 97–2003 | `.xlsx`, `.xls` | `office/sheet` |

| Typ | Elternteil | Locator | Bezeichnung |
| --- | --- | --- | --- |
| `office/section` | Datei | `section_no` | „Abschn. {section_no}" |
| `office/slide` | Datei | `slide_no` | „Folie {slide_no}" |
| `office/sheet` | Datei | `sheet_no`, `sheet` | „Blatt {sheet}" |
| `office/section_figure` | Abschnitt | `section_no`, `media` | `visual="drawn"` |
| `office/slide_figure` | Folie | `slide_no`, `media` | `visual="drawn"` |

| Node | Eingang → Ausgang | Zeichnet Rendition auf |
| --- | --- | --- |
| `office:sections` | Datei → Abschnitt | `docx` (für eine `.doc`) |
| `office:slides` | Datei → Folie | `pptx` (für eine `.ppt`) |
| `office:sheets` | Datei → Blatt | `xlsx` (für eine `.xls`) |
| `office:section_figures` | Abschnitt → Abbildung | — |
| `office:slide_figures` | Folie → Abbildung | — |

Ein Word-Dokument wird **an seinen Überschriften** geteilt, nicht in Seiten —
eine `.docx` hat keine Seiten, bis etwas sie setzt. Eingebettete Bilder werden
Abbildungen, die die Sehschritte der Plattform beschreiben können.

**Alte Binärformate.** Eine `.doc`, `.ppt` oder `.xls` wird als die `.docx`,
`.pptx` oder `.xlsx` gelesen, die der Helper `convert` aus ihr macht. Der
teilende Schritt fragt über `step.derived(item, "docx", …)`, das je Datei und
Generation einmal umwandelt und das Ergebnis als Rendition aufzeichnet; die
Abbildungsschritte, der Abbildungszeichner und der Viewer lesen danach diese
Kopie. Ohne eingestellten Helper ist eine alte Datei ein Item-Fehler
(„braucht den Konverter"), und die übrigen Formate bleiben unberührt. Eine
`.doc`, die in Wahrheit eine `.docx` unter altem Namen ist, wird als sie
selbst gelesen.

**Schriften, die keine Buchstaben sind.** Ein Word- oder PowerPoint-Lauf in
einer Symbol- oder Wingdings-Schrift wird als die Glyphen gelesen, die er druckt
(`ooxml.in_fonts`): Word nennt die Schrift des ASCII-Bereichs und die des Rests
getrennt, und DrawingML nennt eine eigene Symbolschrift (`a:sym`). Eine per
Nummer eingefügte Glyphe (`w:sym`, Einfügen → Symbol) wird überhaupt gelesen;
vor 2026-12-10 fiel sie weg. Eine Zelle einer Arbeitsmappe in einer solchen
Schrift wird ebenso gelesen, und ebenso ein Lauf einer Rich-Text-Zelle: der
Read-only-Modus von openpyxl gibt die Schrift der Zelle, faltet einen Rich-Text
aber zu reinem Text, daher werden diese Läufe aus den Shared Strings gelesen
(`xlsx._rich_strings`). Was weiterhin als privater Symbol-Code ankommt, schreibt
der Kern ([Datenmodell](../develop/data-model.md#one-spelling)).

**Eine gelesene Datei wird sofort losgelassen.** python-docx, python-pptx und
openpyxl bauen ein Paket, dessen Teile auf es zurückzeigen; ein nach dem
Lesen fallen gelassenes Dokument ist also ein Referenzzyklus, der noch jeden
Teil der Datei hält. CPython gibt einen Zyklus erst frei, wenn sein
Zyklensammler läuft, und der richtet sich danach, wie viele Objekte angelegt
wurden, nicht wie viele Bytes sie halten: Das installierte Plugin wuchs auf
22 GiB an Präsentationen, auf die niemand mehr zeigte, und wurde wegen
Speichermangels beendet (2026-12-17). Jeder Parser endet deshalb mit einer
vollen Sammlung (`ooxml.lets_go`); gemessen mit acht Threads, die eine
250 MB große Präsentation lesen, bleibt der RSS bei 0,3 GiB, statt über
13 GiB zu steigen. Wächter `test_a_parsed_office_file_leaves_no_garbage.py`.

**Bereitschaft:** eine Fähigkeit je Format. `docx`, `pptx` und `xlsx` werden
geprüft, indem je eine minimale Datei tatsächlich gelesen wird; `doc`, `ppt`
und `xls`, indem gefragt wird, ob der Helper antwortet (`helpers.ready`).

**Weichen.** Bestehende Pipelines lernen neu beanspruchte Dateitypen über
`tools/route_claimed_file_types.py`, das vorher sagt, was neu rechnet. Eine
Dateiart-Weiche in einer Pipeline ist eine exklusive Tabelle über einen Fakt
(Plugin, Inhaltstyp oder Endung), und ein Schritt darunter ist nach seinem
Ausgangsport geschlüsselt; ein neuer Zweig schlüsselt die anderen also nicht
neu.

**UI:** ein Leser auf WebAssembly-OOXML-Parsern, mit einem Chunk je Format,
damit eine Arbeitsmappe nicht die Präsentations-Engine lädt; alles unter dem
`assets`-Verzeichnis ausgeliefert. Ein Abschnitt wird über seine Sätze
wiedergefunden. Eine alte Binärdatei zeichnet der Leser zuerst selbst und
lässt sich nur umwandeln, was er nicht lesen kann
(`contentUrl(id, { rendition: "docx", make: true })`, bedient von
`plugin.rendition("docx", …, of=["application/msword"])`).

## Klartext-Plugin

**Beansprucht** `text/plain` (`.txt`) und `text/markdown` (`.md`,
`.markdown`), beide mit `subdivides="section"`. Sonst nichts: Eine `.csv`, eine
`.log` oder Quellcode ist auch Text, aber ob es sich lohnt, sie in Abschnitte
zu teilen, ist eine eigene Entscheidung, und ein Anspruch lässt sich einer
einmal geteilten Datei nicht wieder nehmen.

| Typ | Eltern | Locator | Label |
| --- | --- | --- | --- |
| `plaintext/section` | Datei | `section_no`, `first_line`, `last_line`, `start`, `end` | „Z. {first_line}–{last_line}“ (englisch "lines 120–158") |

Die Adresse ist der **Zeilenbereich** und daneben der **Bytebereich**
`[start, end)`. Ein Mensch prüft ein Zitat in eine Textdatei, indem er im
Editor zu einer Zeile springt; der Leser fragt den Kern nach genau diesen
Bytes. Zeilen werden gezählt wie ein Editor sie zählt (`\r\n`, `\r` und `\n`
beenden je eine, ab 1), und beide Bereiche entstehen im selben Durchgang aus
denselben Zeilenumbrüchen. Zeilen und Bytes sind als `line` und `byte`
deklariert, nicht als `int`, damit der Kern sie nicht als Zahlen behandelt, die
ein Mensch sagen würde („Abschnitt 3“ ist eine, Byte 48213 nicht).

Der Text eines Abschnitts ist **genau seine Zeilen**, mit `\n` dazwischen;
nichts wird wiederholt, nichts fällt weg. Ein Kapitel, das weiterläuft, wird in
einem zweiten Abschnitt mit derselben Überschrift als Label fortgesetzt, nicht
im Text wiederholt.

| Node | Eingang → Ausgang | Ports | Parameter |
| --- | --- | --- | --- |
| `plaintext:sections` | Datei → Abschnitt | `out`, `empty`, `error` | `split_level` (Vorgabe 2), `max_chars` (Vorgabe 3000) |

`text=True` und gepinnt (`V_SECTIONS`). So teilt er:

- **Markdown** an jeder ATX- (`#`) oder Setext-Überschrift (`===`, `---` unter
  einer Zeile) bis `split_level`; tiefere Überschriften bleiben in ihrem
  Abschnitt. Ein `#` in einem umzäunten Codeblock oder im YAML-Vorspann ist
  keine Überschrift, und direkt aufeinanderfolgende Überschriften beginnen
  gemeinsam einen Abschnitt.
- **Klartext** an Leerzeilen, Absätze zu einem Abschnitt bis `max_chars`
  gepackt.
- Ein Abschnitt, der länger als `max_chars` ist, wird an einem Absatz
  geschnitten, wo es einen gibt, sonst an einer Zeile, und eine einzelne noch
  längere Zeile in der Zeile (an einem Leerzeichen, wo es eines gibt). Eine
  Logdatei ohne Leerzeilen wird zu Abschnitten aus ganzen Zeilen.
- **Kodierung:** Eine Byte-Order-Mark entscheidet (UTF-8, UTF-16 LE, UTF-16
  BE); ohne eine ist gültiges UTF-8 UTF-8 und alles andere Windows-1252, dessen
  fünf undefinierte Bytes als die C1-Steuerzeichen gelesen werden, als die ein
  Browser sie liest. Eine Datei ohne Mark, deren erste 4 KiB NULs nur auf einer
  Seite der Code-Units tragen (mindestens die Hälfte davon, auf der anderen
  Seite höchstens ein Zehntel so viele) und die durchgehend als UTF-16
  dekodiert, ist UTF-16 LE oder BE; der Viewer sieht dieselben 4 KiB an, also
  lesen beide die Datei gleich. Jedes andere NUL-Byte wird abgelehnt: Eine
  Binärdatei unter einer Textendung ist ein Item-Fehler („not a text file“),
  kein Rauschen im Index. Eine leere oder nur aus Leerzeilen bestehende Datei
  verlässt den Node über `empty`.

Welche Art er bekommen hat, erfährt der Node aus dem `media_type` des Items,
dem aufgezeichneten Inhaltstyp der Datei, den der Kern in jedes `mpa/file`-Item
legt, das er einem Beansprucher gibt ([Contract](./contract)).

**Speicher.** Nur die Standardbibliothek. Das SDK übergibt die Datei als
Ganzes, sie wird also einmal gehalten; Zeilen werden einzeln dekodiert, und
nur der Abschnitt im Aufbau wird als Text gehalten. Gemessen an einer 300 MB
großen Klartextdatei: 6,7 s, 101.420 Abschnitte, eine Spitze von etwa der
doppelten Dateigröße während des Teilens (die Bytes plus der Text der
Abschnitte); das Serialisieren des Ergebnisses für den Kern kommt noch einmal
etwa ebenso viel hinzu. Das Release gibt dem Plugin 2 GiB.

**Weichen.** Eine neu angelegte Pipeline zeichnet für den Abschnittstyp einen
Zweig wie für jeden anderen Text-Teiltyp: den Teiler, dann `store.item` (Text
ab der niedrigsten Stufe, Vektor ab Standard), `llm.extract` und die
Attributableitung, und keinen Sehschritt. `tools/route_claimed_file_types.py`
fügt einer bestehenden Pipeline nichts hinzu: Es erweitert eine
Dateiart-Weiche nur um einen Teiltyp, für den die Pipeline schon einen Zweig
hat, und eine vor diesem Plugin angelegte Pipeline hat keinen
Abschnittszweig. Zeichnen Sie einen im Editor (oder beginnen Sie mit einer
neuen Anlage).

**UI:** ein Leser, der nie die ganze Datei hält. Er listet die Abschnitte der
Datei (Adressen, keinen Text), fasst sie zu Bereichen von etwa 48 KB zusammen
und fragt den Kern nur nach diesen Bytebereichen, einige um das Gezeigte herum,
weitere beim Scrollen, die fernen gibt er wieder frei; ein Kern, der die Größe
einer Datei nicht kennt, antwortet mit der ganzen Datei, und der Leser liest
den Strom dann nur bis zum Ende seines Bereichs. Klartext erscheint mit
Zeilennummern; Markdown wird gezeichnet (mit den GitHub-Erweiterungen, über
`mdast` in Vue-Knoten, nie `innerHTML`), mit einem Schalter zum Quelltext. Rohes
HTML wird nicht gezeichnet, ein Bild erscheint als sein Alternativtext und wird
nicht geladen, und ein Link behält sein Ziel nur für `http`, `https` und
`mailto`. Ein Zitat öffnet an seinem Abschnitt, in dem die Belegsätze
(`focus.passages`) markiert werden, wo sie stehen, sonst die Suchbegriffe. Eine
noch nicht geteilte Datei wird von vorn gelesen, Bereich für Bereich, und sagt
das. Sprung zu einer Zeile, Herunterladen, Zitieren durch Ziehen einer
Auswahl, ein veralteter Pin mit „Aktuelle Fassung öffnen“ und eine gezeichnete
Bildlaufleiste wie bei den anderen Lesern.

## Der Helper: `office-convert`

`python/office-convert` ist ein eigener Dienst ohne Netz, der LibreOffice
hinter drei Operationen betreibt: `doc-to-docx`, `ppt-to-pptx` und
`xls-to-xlsx`. Er ist das durchgearbeitete Beispiel auf der Seite
[Helper](./helpers).

## Was Sie für ein eigenes Plugin abschauen können

| Sie wollen … | Sehen Sie sich an |
| --- | --- |
| eine Datei teilen und ihren Text anbieten | `pdf:extract`, `office:sections`, `plaintext:sections` |
| Items auf Zweige verteilen | `pdf:route`, `pdf:layout_route` |
| ein Sehmodell ausgeben | `pdf:transcribe`, `pdf:blocks_vlm` |
| eine Form der ganzen Datei machen und aufzeichnen | `pdf:searchable`, `office:sections` mit `step.derived` |
| eine Form nutzen, wenn es sie gibt | `pdf:blocks_ocr` mit `step.rendition_path` |
| eine große Datei im Browser Bereich für Bereich lesen | `js/plaintext-plugin-ui` (`ranges.ts`, `items.chunksOf`) |
| Bereitschaft je Fähigkeit melden | `mpa_office_plugin._ready`, `decode`/`tesseract` des PDF-Plugins |
| Node-Versionen pinnen | Konstanten `V_*` in `mpa_pdf_plugin/__init__.py` |
| Ausschnitte auf Anfrage zeichnen | `@plugin.media` im PDF- und im Office-Plugin |
| einen Helper ohne Netz rufen | `mpa_office_plugin/legacy.py` |
