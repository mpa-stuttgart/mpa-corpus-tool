# Der Plugin-Contract

Diese Seite beschreibt jede Erklärung, die ein Plugin abgeben kann, und das
Protokoll, mit dem der Kern (im SDK: Host) seine Schritte rechnen lässt. Alle Namen sind die
von `mpa_plugin_sdk` (`python/plugin-sdk/src/mpa_plugin_sdk/`). Das SDK
spricht den Contract `CONTRACT = "1.0"`; ein Kern mit einer anderen
Hauptversion lehnt das Plugin mit Begründung ab.

## Das Manifest

`GET /` liefert das Manifest, das `Plugin.manifest()` aus Ihren Erklärungen
baut. Seine Form:

```text
{ id, contract, version, name, requires,
  analysis:     { nodes: [...], fields: [...] },
  presentation: { content_types, file_types, media, renditions, ui },
  readiness: true,            # nur mit einem @plugin.readiness-Handler
  storage: {...} }            # nur bei einem Storage-Plugin
```

Jedes **optionale** Feld erscheint nur, wenn es gesetzt ist. Das ist keine
Sparsamkeit: Der Kern bildet einen Digest des Manifests, und ein Feld, das
immer mitgeschrieben würde, verschöbe am Tag seiner Einführung den Digest
jedes ausgelieferten Plugins.

`Plugin(requires=[{"id": "anderes-plugin", …}])` nennt andere Plugins, von
denen dieses abhängt; der Kern schaltet Plugins in Abhängigkeitsreihenfolge
frei und lehnt einen Zyklus oder eine fehlende Abhängigkeit ab.

### Namensräume

Alles, was Sie benennen, ist ein **bloßer** Name, und der Kern setzt Ihre
Plugin-Id davor:

| Sie schreiben | Der Kern registriert |
| --- | --- |
| `node(kind="split")` | `wordcount:split` |
| `content_type(id="paragraph")` | `wordcount/paragraph` |
| `field("author")` | `wordcount/author` |
| `Capability(id="tesseract")` | `pdf/tesseract` |
| `node(aspects=["figures"])` | `pdf/figures` |

Den Typ eines anderen Plugins oder des Kerns schreiben Sie voll aus
(`mpa/file`, `mpa/page`). Die Plugin-Id `mpa` ist reserviert. Weil der Kern
die Präfixe setzt, kann kein Plugin einen eingebauten oder einen fremden Namen
beanspruchen.

## Versionen und Fingerprints {#versionen-und-fingerprints}

Die Ergebnisse jedes Schritts liegen unter einem `step_key`: einem
Fingerprint aus Node-Art, Parametern und **Herkunft**, `plugin_id@version`.
Der Code eines Schritts ist ebenso Eingabe seines Ergebnisses wie ein Prompt,
also muss sich die Version mit dem Code bewegen — sonst liest der Kern alte
Ergebnisse weiter, als hätte der neue Code sie erzeugt.

Zwei Versionen spielen mit:

- **Die Plugin-Version** (`Plugin(version=…)`) muss sich mit jeder Änderung
  am Manifest bewegen. Der Kern merkt sich je Version den Digest des zuletzt
  gesehenen Manifests und **lehnt ein Manifest ab, dessen Inhalt sich unter
  unveränderter Version bewegt hat** — aus dem Vergessen wird ein Startfehler
  statt eines still falschen Korpus.
- **Die Node-Version** (`plugin.node(version=…)`) ist die Version des Codes
  dieses Schritts, und nach ihr ist der Schritt geschlüsselt. Fehlt sie,
  springt die Plugin-Version ein, und jeder Schritt des Plugins rechnet neu,
  sobald sich irgendetwas am Manifest ändert.

```python
V_EXTRACT = "2026-10-21.1"

@plugin.node(kind="extract", version=V_EXTRACT, input_type="mpa/file",
             output_type=PAGE, …)
def extract(step, item): …
```

Pinnen Sie jeden Node, und heben Sie die Version eines Nodes an, wenn sich
ändert, was **er** macht — sein Code, eine Hilfsfunktion, die er ruft, ein
Standardwert, den er liest. Das PDF-Plugin pinnt jeden Node (Konstanten
`V_*`). Wer mit dem Pinnen anfangen will, ohne etwas neu zu rechnen, setzt
jeden Node auf die Plugin-Version, unter der er zuletzt lief: Der Schlüssel
ist derselbe String. Eine Node-Version darf weder leer sein noch `@`
enthalten.

## Dateitypen

```python
plugin.file_type(
    media_type="application/pdf",
    extensions=[".pdf"],
    subdivides="mpa/page",
    name={"de": "PDF-Bericht", "en-US": "PDF report"},
    icon='<svg …>…</svg>',
    local=("open", "reveal"),
)
```

| Parameter | Bedeutung |
| --- | --- |
| `media_type` | Was die Datei auf der Leitung ist; verglichen mit dem eingetragenen Inhaltstyp der Datei |
| `extensions` | Gilt an der Hochladetür, wo Browser und Freigaben unzuverlässige Header schicken: Der Beansprucher einer Endung entscheidet ihren Medientyp. Beanspruchen sie zwei, entscheidet keiner |
| `subdivides` | Der **eine** Typ, in den eine Datei dieser Art zerfällt |
| `icon` | Ein SVG-String, vom Kern gegen eine Erlaubnisliste bereinigt, gezeichnet mit `currentColor` |

Wer einen Dateityp erklärt, wird **Beansprucher** dieser Art Datei. Nur
beanspruchte Dateien kommen in den Bestand; der Kern öffnet selbst keine
Datei.

`subdivides` verbindet zwei Erklärungen, die sonst nichts verbinden konnte:
wie eine Datei heißt und was ein Node erzeugt. Damit kann der Kern vor einem
Lauf warnen — „dreißig Dateien dieser Art, und kein Zweig erzeugt ihre
Teile" — und einen Graphen ablehnen, der dieselben Dateien zweimal teilen
würde. Eine Datei wird **einmal** geteilt: Zwei Teilarten für dieselbe Stelle
führten jede Fundstelle doppelt im Index. Zwei Plugins, die denselben
Medientyp verschieden teilen, lehnt der Kern beim Freischalten ab.

## Inhaltstypen

```python
plugin.content_type(
    "figure", parent="mpa/page",
    name={"de": "Abbildung", "en-US": "Figure"},
    name_plural={"de": "Abbildungen", "en-US": "Figures"},
    locator={"page_no": "int", "x0": "float", "y0": "float",
             "x1": "float", "y1": "float"},
    label={"de": "S. {page_no}", "en-US": "p. {page_no}"},
    visual="drawn",
)
```

| Parameter | Bedeutung |
| --- | --- |
| `parent` | Der Typ, unter dem Items dieses Typs hängen (bloß für eigene, voll für fremde) |
| `locator` | Die Schlüssel der Adresse eines Items, mit Typ. Der Kern prüft jeden Locator vor dem Schreiben |
| `label` | Wie sich ein Zitat darauf liest, als Vorlage über Locator-Schlüssel. Der Kern erfindet keine; derselbe String steht im Prompt eines Modells |
| `name_plural` | Das Wort, in dem sich die Größe einer Datei zählt („40 Blätter") |
| `citable`, `indexable` | Ob ein Item zitierbar ist und ob sein Text in den Fundstellenindex geht |
| `visual` | Dass ein Item **ein Bild hat**: `"drawn"` (Ihr `@plugin.media`-Handler zeichnet es), `"file"` (die Datei ist das Bild), `"blob"` (Bytes, die Sie als `Made(blob_ref=…)` übergeben haben) |
| `described` | Mit `visual`: ob das Bild ein **Gegenstand** ist, den die Sehschritte der Plattform beschreiben. `False` für eine Seite, die nur zum Lesen gezeichnet wird |

`visual` stellt Ihre Items vor die Sehschritte der Plattform (`vision.describe`,
`vision.analyze`, die visuelle Einbettung), ohne dass Sie einen davon
schreiben. Erklären Sie es nur für ein Bild, das Sie auch liefern können.

Jeder Teil ist ein **Item** in einer Tabelle, und `items.make` ist die einzige
Tür, durch die Items entstehen. Diese Tür hält vier Zusagen, die kein
Erzeuger allein halten kann: Ein Satz Teile wird ersetzt, nie angehängt; die
Position (Ordinalzahl) gehört dem Kern, die Adresse dem Locator; eine Datei
wird einmal geteilt; und eine vorhandene Teilung wird **übernommen**, über
den Vergleich der Adressen — so überleben Item-Ids, und die Zitate, die auf
sie zeigen, ein erneutes Rechnen.

## Nodes

```python
@plugin.node(kind="transcribe", version=V_TRANSCRIBE,
             input_type="mpa/page", group="model",
             outputs=("out", "error"),
             params={"model": {"type": "model", "default": "…",
                               "affects_output": True}},
             model_param="model", text=True, reads_source=True,
             name={"de": "Seite transkribieren", "en-US": "Transcribe page"},
             description={"de": "Liest eine gescannte Seite mit einem Sehmodell."})
def transcribe(step, item): …
```

| Parameter | Bedeutung |
| --- | --- |
| `kind` | Bloße Node-Art |
| `input_type`, `output_type` | Der Typ, auf dem der Node arbeitet, und der Typ der Items, die er erzeugt |
| `outputs` | Die Ports, über die ein Item den Node verlassen kann. Vorgabe `("out", "error")`. Weichen erklären ihre Zweige (`("text", "scan", "error")`) |
| `group` | Gruppe in der Palette des Editors (`ingest`, `detect`, `model`, `flow`) |
| `params` | Parameter auf der Karte, je mit `type`, `default`, `affects_output` (ob er in den Fingerprint eingeht) |
| `model_param` | Welcher Parameter das Modell trägt. Pflicht, um über den Kern ein Modell auszugeben |
| `text=True` | Der Node erzeugt eine **Lesung** eines Teils. Mehrere Zweige dürfen denselben Teil lesen; nur erklärte Erzeuger kommen für die Veröffentlichung in Frage |
| `reads_source` | Der Node liest die Bytes der Datei |
| `renditions` | Formen der ganzen Datei, die der Node aufzeichnet (siehe [Kern-Dienste](./host-services#renditions)) |
| `attributes=True` | Der Node sagt Tatsachen über die Datei. Nur mit `input_type="mpa/file"` |
| `requires` | Die bloße Id einer Fähigkeit, die Ihr `@readiness`-Handler meldet |
| `aspects` | Die Aspects, denen der Schritt dient; er rechnet nur für Dateien, die einen davon wollen |
| `singleton` | Höchstens eine Instanz je Pipeline |
| `name`, `description` | Wie der Schritt auf der Karte heißt und was er tut, je Sprache. Sagen Sie beides: Ohne sie zeigt die Karte die rohe Id |
| `version` | Die eigene Version des Nodes (siehe oben) |

### `text=True` — eine Lesung anbieten

Ein Teil lässt sich auf mehrere Arten lesen: Textebene einer Seite,
Tesseract, ein Sehmodell. Ein Schritt, der `text` zurückgibt (oder `Made`-Items
mit Text) und `text=True` erklärt, ist ein Kandidat; welche Lesung für ein
Item veröffentlicht wird, entscheidet die Pipeline, nicht das Plugin. Ein
unerklärter Erzeuger kommt nie in Frage.

Nehmen Sie `Made(label=…)` für das, was Sie **wissen** und was nichts
überbieten soll — eine Bildunterschrift, einen Blattnamen, den genauen Text
einer Tabellenzelle. `text` ist eine Lesung, die ein späterer Schritt
überbieten darf; `label` nicht.

Der Kern speichert Ihr `text` und `label` in seiner einen Schreibweise:
Ligaturen aufgelöst, Doppelgänger gefaltet, Mojibake repariert, die privaten
Codes von Symbol als die Buchstaben gelesen, die sie drucken
([Datenmodell](../develop/data-model.md#one-spelling)). Was das Dokument selbst
braucht, ist Ihre Sache. Nur ein Schriftname sagt, dass ein Lauf in Symbol σ
meint, wo er `s` schreibt; `mpa_plugin_sdk.glyphs.from_font(text, font)` bildet
einen solchen Lauf ab.

### `requires=` — was installiert sein muss

```python
@plugin.readiness
def ready():
    return [Capability(id="tesseract", ok=have_tesseract(), detail="tesseract fehlt")]

@plugin.node(kind="searchable", input_type="mpa/file", requires="tesseract", …)
```

Meldet das Plugin die Fähigkeit als nicht `ok`, hält der Scheduler den
Schritt mit dem Grund `not_ready` zurück, statt ihm Tausende Dateien zu
geben, die eine nach der anderen scheitern. Eine Fähigkeit, über die niemand
berichtet, gilt als vorhanden. Die Bereitschaft wird live gefragt (30 s
zwischengespeichert); der Handler muss billig und lokal sein und darf nicht
werfen — ein werfender Handler wird als „kann es nicht sagen" gemeldet, ein
dritter Zustand.

### `aspects=` — wofür der Schritt da ist

Ein **Aspect** ist das, *wofür* eine Datei analysiert wird (Abbildungen,
Transkription mit Modell, eine Tiefenlesung). Eine Bereitstellung wählt
Aspects je Projekt, Ordner oder Datei; ein Schritt, der Aspects nennt, rechnet
nur für Dateien, die mindestens einen davon wollen. Eine Annotation ist ein
Deckel und vererbt sich nicht nach unten. Ohne Angabe rechnet der Schritt für
jede Datei — sicher, aber selten richtig für einen Schritt, der ein Modell
ausgibt. `requires` betrifft die Maschine, `aspects` die Arbeit.

## Handler und Ergebnisse

Ein Handler nimmt `(step, item)`. Heißt der zweite Parameter `items`, wird er
**einmal je Slice** mit dem ganzen Stapel gerufen und gibt
`{item_id: Result}` zurück — für einen Schritt, der alles in einen
Modellaufruf bündelt.

| Ein Handler gibt zurück | Bedeutung |
| --- | --- |
| `Result(...)` | Die volle Antwort: Ausgang, Text, Locator, erzeugte Items, Rendition, Attribute |
| `str` | Text auf dem Standard-Port |
| `Made` / `list[Made]` | Erzeugte Items |
| `Answer` (aus `step.chat`) | Ihr Text, oder `outcome="error"`, wenn der Aufruf scheiterte |
| `None` | Nicht erledigt — das Item bleibt offen |

Felder von `Result`:

| Feld | Bedeutung |
| --- | --- |
| `outcome` | Der Port, über den das Item den Node verlässt; muss erklärt sein |
| `text`, `locator` | Eine Lesung des Eingangs-Items und seine Adresse |
| `items` | `Made`-Einträge — neue Items vom `output_type` des Nodes |
| `rendition` | Eine `Rendition` aus `put_rendition` oder `derived` |
| `attributes` | Tatsachen über die Datei, unter bloßen Feldnamen |
| `error` | Ein Satz für einen Menschen: was mit diesem Item nicht stimmte (höchstens 300 Zeichen) |
| `detail` | Maschinenförmige Evidenz, als JSON neben `error` gespeichert |

Felder von `Made`: `text`, `label`, `locator`, `ordinal` (ein Wunsch zur
Reihenfolge; der Kern macht daraus Positionen), `meta`, `blob_ref`,
`parent_id`.

Der Kern prüft ein Ergebnis, bevor er etwas schreibt: Der Ausgang muss ein
erklärter Port sein, der Typ erzeugter Items kommt aus dem Manifest und nicht
aus der Antwort, und Locators müssen die Schlüssel ihres Inhaltstyps
verwenden.

## Felder

```python
plugin.field("author", name={"de": "Verfasser", "en-US": "Author"}, facet=True)
plugin.field("sheet_names", type="multi", name={"de": "Blätter"})

@plugin.node(kind="properties", input_type="mpa/file", attributes=True)
def properties(step, item):
    doc = load(step.fetch(item))
    return Result(attributes={"author": doc.author,
                              "sheet_names": [s.name for s in doc.sheets]})
```

Feldtypen sind `string`, `text`, `int`, `date` (`YYYY[-MM[-DD]]`), `enum` und
`multi`. `facet=True` bietet das Feld in den Suchfiltern an; `vocabulary`
nennt eine Vokabular-Gruppe, die seine Werte beschriftet; `icon` ist ein
bereinigtes SVG.

Attribute sind eine **vollständige Aussage**, keine Ergänzung: Ein Feld, das
Sie weglassen, nimmt der Kern weg. `{}` heißt „nachgesehen, nichts gefunden";
`None` heißt „nicht meine Sache" und lässt die vorige Aussage stehen. Nur ein
Node über `mpa/file` darf Attribute sagen — über Teilen löschte jeder Teil,
was der vorige gesagt hat. Sagen zwei Schritte etwas zum selben Feld, gewinnt
der spätere im Graphen.

## Zeichnungen

```python
@plugin.media(content_type="figure", media_type="image/png")
def draw(step, item):
    return Media(data=render_crop(step.fetch(item), item["locator"]),
                 media_type="image/png")
```

Eine Zeichnung ist eine **Funktion des Items**, kein aufbewahrtes Erzeugnis:
Der Kern fragt `POST /media`, wenn er ein Bild braucht
(`GET /api/items/{type}/{id}/media`), und hält es je Generation vor. Eine vom
Browser angefragte Zeichnung hat eine eigene Frist (`MPA_PLUGIN_DRAW_TIMEOUT`,
Vorgabe 60 s).

## Das Protokoll von `POST /run`

Der Kern schickt je Slice eine Anfrage:

```json
{ "contract": "1.0", "kind": "split", "step_key": "…",
  "params": {"min_chars": 1},
  "input_type": "mpa/file", "output_type": "wordcount/paragraph",
  "parallel": 8,
  "items": [ { "id": 42, "type": "mpa/file", "file_id": 42,
               "file_version": 3, "locator": {},
               "media_type": "text/markdown",
               "content_url": "/api/content/42?version=3" } ] }
```

Ein Datei-Item trägt `media_type`, den Inhaltstyp, unter dem die Datei
aufgezeichnet ist; ein Plugin, das mehrere Arten beansprucht, erfährt so, welche
es bekommen hat, ohne aus Bytes oder einem Namen zu raten (das Klartext-Plugin
liest Markdown und Klartext verschieden). Items eines Teiltyps tragen
zusätzlich `ordinal` und `meta`. Bytes stehen nie darin.

Die Antwort ist **NDJSON** (`application/x-ndjson`): ein JSON-Objekt je Zeile,
die letzte ist das Ergebnis.

```text
{"progress": {"note": "slice", "done": 0, "total": 64}}
{"result": {"item_id": 4711, "outcome": "out", "items": [...]}}
{"progress": {"note": "item", "done": 1, "total": 64, "item": 4711}}
{"progress": {"note": "computing", "items": [4712], "cpu_s": 14.2}}
{"progress": {"note": "waiting on the host's model", "waited_s": 15}}
{"results": [...]}
```

Trägt die Anfrage `"stream_results": true` (der Kern schickt es immer), geht
das Ergebnis jedes Items als Zeile `{"result": …}` hinaus, sobald das Item
fertig ist, in der Reihenfolge, in der die Items fertig werden; die letzte
Zeile enthält nur noch die Ergebnisse, die noch nicht gesendet wurden. Eine
Slice, die der Kern aufgibt — länger still als die Frist, eine Fehlerzeile,
ein verschwundener Prozess —, verliert dann nur die Items, die noch nicht
fertig waren: Der Kern schreibt jedes angekommene Ergebnis, der Rest geht
ungerechnet und ohne Versuch zurück. Ohne das Flag antwortet das SDK wie
bisher, alles in der letzten Zeile.

### Eine Frist fürs Schweigen, keine für die Arbeit

Der Kern gibt einer Slice **keine Gesamtfrist**. Er gibt ihr eine Frist fürs
Schweigen, `MPA_PLUGIN_TIMEOUT` (Vorgabe 300 s), und jede Zeile setzt sie
zurück. Eine Slice darf eine Stunde dauern, wenn die Arbeit eine Stunde
dauert; ein Plugin, das wirklich stehen geblieben ist, fällt nach wenigen
Minuten auf.

Die Zeilen schreibt das SDK für Sie:

- eine, wenn die Slice beginnt, und eine je abgeschlossenem Item (auch
  gescheiterte zählen);
- alle `MPA_PLUGIN_PROGRESS_S` (Vorgabe 15 s) eine, solange ein Handler an
  einer Tür des Kerns wartet (`fetch`, `chat`, `wake_model`, `put_rendition`);
- alle `MPA_PLUGIN_PROGRESS_S` eine, die die Items nennt, deren Threads
  **rechnen**, abgelesen an der CPU-Uhr des jeweiligen Threads: Eine 1,6 GB
  große Präsentation zu öffnen ist ein einziger Bibliotheksaufruf, aus dem
  niemand berichten kann. Ein blockierter Thread — ein Deadlock, ein Socket
  außerhalb der Türen des Kerns — verbraucht keine CPU und sagt nichts; ein
  Plugin, das wirklich hängt, fällt also weiterhin auf.

Ein Handler, dessen **einzelnes Item** länger als die Frist außerhalb seines
eigenen Threads läuft — OCR eines 200-seitigen Scans in einem Kindprozess,
während der Thread des Handlers nur wartet —, meldet sich selbst:

```python
for n, page in enumerate(pages, 1):
    ocr(page)
    step.progress("page", done=n, total=len(pages))
```

Ein Plugin, das stattdessen schlichtes `application/json` antwortet (etwa
weil `dispatch` in einem anderen Rahmenwerk hängt), funktioniert weiter; die
Frist gilt dann für den ganzen Aufruf. Eine Antwort, die ohne Ergebniszeile
endet, ist ein Fehler.

#### Reden ist kein Fortgang

Eine Meldung kann für immer wahr sein. Ein Parse, der hinter dem Byte-Budget
des Office-Plugins anstand, meldete alle fünfzehn Sekunden „waiting for the
parse budget“, so lange der Parse vor ihm dauerte, und am 2026-12-20 waren
so fünfundvierzig Slices seit sieben bis vierzehn Stunden offen, neunzehn
davon auf einem Step, der nichts mehr schuldete — jede hielt einen Teil der
Slice-Obergrenze von den Dateien fern, die noch offen waren. Darum führt der
Kern eine zweite Uhr, `MPA_PLUGIN_STALL` (Vorgabe 3600 s): Eine
Ergebniszeile oder eine Meldung mit einem Zähler, den er noch nicht gehört
hat (`done`), bringt die Slice **voran**; eine Meldung, dass das Plugin
wartet oder rechnet, hält den Socket offen und tut das nicht. Eine Slice,
die so lange nicht vorangekommen ist, wird abgebrochen wie eine schweigende.
Was geliefert wurde, wird geschrieben; angelastet wird der Abbruch den Items,
die die letzte `computing`-Meldung nannte, so wie ein gestorbener Prozess
seinen Items: in der Menge verdächtig, dann allein geschickt, und nach zwei
Abbrüchen allein als Fehler erledigt. Ein Item, das nur wartete, geht ohne
Versuch zurück.

Ein Plugin erfährt, dass der Kern gegangen ist: Das SDK setzt `step.gone`,
wenn der Kern auflegt, ein noch nicht begonnenes Item wird nicht begonnen,
und ein Warten des Plugins selbst sollte nachsehen und mit `HostUnreachable`
gehen (das Parse-Budget des Office-Plugins tut es).

### Was ein Item gekostet hat: `cpu_ms`, `ms` und `tokens` {#was-ein-item-gekostet-hat}

Jede Ergebniszeile, die das SDK schreibt, trägt zwei optionale Zahlen: `ms`,
die Wanduhrzeit des Handlers für das Item, und `cpu_ms`, die CPU-Zeit, die es
gekostet hat. Der Kern legt sie in `step_results` ab (und rechnet zu `cpu_ms`
hinzu, was er selbst für das Übernehmen des Ergebnisses aufwendet); die
Nutzungsansicht einer Gruppe summiert sie je Datei, Projekt und Gruppe —
Container-Metriken können das nicht, denn ein Plugin arbeitet für alle Gruppen.

```text
{"results": [{"item_id": 4711, "outcome": "out", "ms": 2140, "cpu_ms": 1310, ...}]}
```

- Das SDK misst den eigenen Thread des Items mit `time.thread_time()`: genau
  im Thread-Pool des Slices, und Warten (auf den Kern, ein Modell, ein Lock)
  zählt nicht.
- Arbeit in einem **Kindprozess** läuft nicht auf dieser Uhr. Wer einen
  startet, rechnet sie mit `charge_cpu(ms)` an (`from mpa_plugin_sdk import
  charge_cpu`); `mpa_plugin_sdk.cpu.finish(process, data, timeout, kill)`
  führt einen gestarteten `Popen` zu Ende und sammelt ihn mit `os.wait4` ein, das
  die User- und System-Zeit des Kindes zurückgibt, auch für ein getötetes oder
  abgestürztes. Die `ocr_seats` des PDF-Plugins rechnen so jeden
  Tesseract-Aufruf an, beide Versuche eines Absturzes eingeschlossen. Die
  CPU-Zeit eines Helpers kommt über `call` an (siehe [Helper](./helpers)).
- Arbeit, die sich **mehrere Items teilen**, wird dem Item angerechnet, während
  dessen sie geschah: Das erste Item einer Datei bezahlt ihr Holen, das Item,
  das eine `step.derived`-Form herstellt, ihre Herstellung. Die Summe über eine
  Datei stimmt.
- Ein **Slice-Handler** (`items`) wird als Ganzes gemessen und seine CPU-Zeit
  gleichmäßig auf die Items verteilt, die er beantwortet, ohne `ms`.
- **Threads, die ein Handler selbst startet**, werden nicht gemessen; ein
  `charge_cpu` aus einem solchen Thread erreicht das Item nur, wenn der Thread
  in einer Kopie des Item-Kontexts läuft (`contextvars.copy_context().run`).

Ein drittes optionales Feld, `tokens`, sagt, was das Item für **Modelle**
ausgegeben hat, je Modell, Dienst und ob die Zahl geschätzt ist:

```text
{"item_id": 4711, "outcome": "out", "ms": 2140, "cpu_ms": 1310,
 "tokens": [{"model": "paddleocr-vl", "service": "rag-ocr",
             "prompt_tokens": 1830, "completion_tokens": 212, "calls": 4},
            {"model": "paddleocr-vl", "service": "", "prompt_tokens": 2400,
             "completion_tokens": 90, "calls": 3, "estimated": true}]}
```

- Einen Aufruf über die Modelltür des Kerns (`step.chat`) rechnet das SDK
  selbst an: die Tür antwortet, was der Aufruf ausgab (`usage`), und das SDK
  schickt `X-Mpa-Accounted: item`, damit die Tür ihn nicht ein zweites Mal
  bucht. Der Kern bucht die Token der Zeile für die Gruppe der eigenen Datei
  des Items — exakt, gleich welche Replik des Kerns den Aufruf beantwortete.
  Eine Anfrage ohne den Header (ein älteres SDK, ein Thread ohne den Kontext
  des Items) bucht die Tür.
- Ein Modell, das Ihr eigener Dienst erreicht, rechnen Sie mit
  `charge_tokens(model, service, prompt, completion, estimated=False, calls=1)`
  an (`from mpa_plugin_sdk import charge_tokens`). Geben Sie `estimated=True`,
  wenn Sie keine Zählung lesen konnten und geschätzt haben; die
  Nutzungsansicht markiert das. Einen leeren `service` benennt der Kern nach
  dem Modell.
- Ein gescheitertes Item trägt seine Token auch: der Aufruf ist ausgegeben.
  Die Token eines Slice-Handlers werden gleichmäßig auf die Items verteilt, die
  er beantwortet. Das Anrechnen wirft nie, und außerhalb eines Items tut es
  nichts.

Diese Felder sind Messungen, nie Ergebnis: Kein Step-Key, keine Node-Version
und kein Manifest bewegt sich mit ihnen. Ein Plugin, das keines sendet,
funktioniert weiter; seine Zeilen behalten `cpu_ms` NULL, und seine Aufrufe der
Modelltür bucht die Tür. Der Contract bleibt `1.0` — die Felder und der Header
sind optional, und die Contract-Version gehört zum Digest jedes Manifests.

## Fehler: Item, Slice, Warten {#fehler-item-slice-warten}

| Was geschieht | Wo es landet |
| --- | --- |
| Ein Handler wirft | **Dieses Item** scheitert über seinen `error`-Port, mit dem Text der Ausnahme als `Result.error` (ein `ValueError`, `LookupError` oder `RuntimeError` so, wie Sie ihn formuliert haben, jede andere Ausnahme mit ihrem Typ davor, `TimeoutError: timed out`); der Rest der Slice läuft weiter. Lassen Sie `"error"` in `outputs` — ohne ihn lässt die Ausnahme die ganze Slice scheitern |
| Sie geben `Result(outcome="error", error="…")` zurück | Das Item gilt mit Ihrem Satz als gescheitert. Für ein Item, das Sie angesehen und verworfen haben |
| Sie geben `None` zurück | Das Item bleibt offen; nichts wird abgeschlossen |
| `HostUnreachable` (oder `HelperUnavailable`) wird geworfen | Die **Slice** geht zurück: `/run` endet mit einer `503`-Zeile, der Kern hält den Schritt an und wartet ab, kein Item wird mit einem Versuch belastet. In einer parallelen Slice werden noch nicht begonnene Items übersprungen |
| Eine Fähigkeit aus `requires` wird als fehlend gemeldet | Der Scheduler verteilt den Schritt nicht (`not_ready`) |

Der Unterschied zählt: Ein Dienst, der neu startet, ist kein kaputtes
Dokument. Ein einzelner Verbindungsfehler während eines Rollouts darf nie eine
gute Datei endgültig als gescheitert markieren. Das SDK wirft
`HostUnreachable` selbst bei Transportfehlern und 5xx-Antworten des Kerns;
ein 404 für ein Item bleibt der Fehler dieses Items. Fangen Sie es im Handler
nicht ab. Ein Transportfehler ist jeder davon: eine abgewiesene Verbindung, ein
Lesen, das `MPA_PLUGIN_FETCH_TIMEOUT` lang still bleibt (60 s, je Lesen und
nicht je Übertragung), ein abgeschnittener Inhalt, eine abgebrochene
Verbindung. Bis 2026-12-18 war es nur der erste; die anderen kamen als eigener
Fehler des Items heraus, und 2.301 gute Office-Dateien wurden in drei Stunden
hoher Last als „timed out“ abgeschlossen.

Ein abgeschnittener Inhalt wird zuerst dort aufgenommen, wo er abbrach: `fetch`
bittet den Kern um den Rest (`Range: bytes=N-`), bis zu fünfmal und nur, solange
jeder Versuch Bytes bringt, die der vorige nicht brachte; erst dann geht die
Slice zurück. Eine Datei über `MPA_PLUGIN_FETCH_MAX_MB` (2.048) ist der eigene
Fehler des Items, gesagt aus der Größe, die der Kern ankündigt, bevor etwas vom
Inhalt gelesen ist; ihre Versuche kosten also keine Übertragung. Eine Datei
dieser Größe gehört auf die Platte, nicht in den Speicher: `step.fetch_path`
(siehe [Kerndienste](./host-services#large-file)).

Schreiben Sie `error` so, wie Sie es jemandem schreiben würden, der Ihren Code
nicht sieht: was Sie versucht haben und was mit dem Item nicht stimmte. Es ist
die Zeile unter dem Item in der Laufansicht und die Überschrift seiner
Fehlerseite.

## Parallelität {#parallelitaet}

Innerhalb einer Slice bearbeitet das SDK Items auf mehreren Fäden. Die Breite
bestimmt der Kern, wenn er eine schickt (`parallel`, aus der eingestellten
Parallelität des Schritts — der Kapazität der Engine dahinter); sonst
`MPA_PLUGIN_PARALLEL` (Vorgabe 4). Ein Handler verbringt seine Zeit meist mit
Warten auf die Bytes oder das Modell des Kerns, also lohnen sich Fäden.

Das ist durch die Bauart sicher: Ein Handler hält keine
Datenbankverbindung und bekommt ein Item. Für Sie folgen zwei Regeln:

- Halten Sie Handler frei von geteiltem veränderlichem Zustand, oder schützen
  Sie ihn.
- Native Bibliotheken, die nicht threadsicher sind oder abstürzen können,
  gehören in einen eigenen Prozess. Das PDF-Plugin ruft Tesseract als
  Kommandozeile auf, einen Prozess je Aufruf (`ocr_seats`): eingebunden
  vertrug Leptonica keinen zweiten Faden, und ein Segfault in Tesseract
  beendete das Plugin und mit ihm jeden laufenden Slice.

**Eine Datei wird einmal je Slice geholt.** Items werden Datei für Datei
abgearbeitet; `step.fetch(item)` hält die Bytes, solange die Slice noch ein
Item dieser Datei schuldet, und lässt sie nach ihrem letzten Item los. Fragen
mehrere Fäden zugleich nach derselben Datei, warten sie an einem Tor und teilen
sich einen Download. Eine Slice mit 64 Seiten eines Berichts ist ein Abruf,
nicht 64.

Jedes Plugin ist im Scheduler des Kerns eine eigene Ressource; ein langsames
Plugin nimmt einem anderen keine Plätze weg.
