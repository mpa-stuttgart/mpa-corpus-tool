# Kern-Dienste

Das sind die *Host-Dienste* des SDK: was der Kern (im SDK: Host) einem Plugin
bereitstellt. Ein Plugin kennt keine Adresse außer `MPA_HOST` und keine
Berechtigung außer seinem Secret. Alles, was es von außen braucht — die Bytes
einer Datei, ein Modell, einen Ort für eine abgeleitete Form —, bekommt es vom
Kern, durch wenige Türen am `Step`-Objekt, das ein Handler erhält. Diese Seite
beschreibt sie.

```text
  Plugin                                   Kern
  ------                                   ----
  step.fetch(item)           GET  /api/content/{file_id}?version=N
  step.fetch_path(item)      GET  /api/content/{file_id}?version=N   (auf Platte)
  step.rendition_of(item,k)  GET  /api/content/{file_id}?rendition=k
  step.rendition_path(...)   GET  /api/content/{file_id}?rendition=k (auf Platte)
  step.put_rendition(...)    PUT  /api/content/{file_id}/rendition/{kind}
  step.chat(...)             POST /api/plugins/model/chat
  step.wake_model(...)       POST /api/plugins/model/wake
```

Jeder Aufruf trägt `X-Plugin-Secret`. Solange ein Handler an einer dieser
Türen wartet, meldet das SDK die Wartezeit alle `MPA_PLUGIN_PROGRESS_S`
Sekunden an den Kern; ein langer Modellaufruf reißt so nie die Frist fürs
Schweigen von `/run`.

## Inhalte holen

```python
data = step.fetch(item)          # die Bytes der Datei des Items
```

Jedes Item einer `/run`-Anfrage trägt eine `content_url`
(`/api/content/{file_id}?version={n}`) — bei einem Teil die Adresse der Datei,
zu der er gehört. `fetch` löst sie gegen `MPA_HOST` auf. Drei Eigenschaften:

- **Auf eine Generation festgelegt.** Die Version in der Adresse ist die
  Version der Datei bei der Planung der Slice. Wurden die Bytes seither
  ersetzt, antwortet der Kern `409`, statt still etwas anderes auszuliefern.
- **Einmal je Slice.** Das SDK hält die Bytes einer Datei, solange die Slice
  noch Items davon schuldet, und teilt einen Download zwischen den Fäden
  (siehe [Parallelität](./contract#parallelitaet)).
- **Bereichsweises Lesen.** Die Inhaltstür beachtet HTTP-`Range` und gibt den
  Bereich an den Speicher weiter; wer einen Ausschnitt einer großen Datei
  liest, überträgt nicht die ganze. Das SDK nutzt das selbst, um zu fragen, ob
  es eine Rendition gibt (`Range: bytes=0-0`).

Ein 404 für ein Item ist der Fehler dieses Items. Ein Verbindungsfehler, eine
Zeitüberschreitung oder ein 5xx wirft `HostUnreachable` und gibt die ganze
Slice zurück, ohne jemanden zu belasten (siehe
[Fehler](./contract#fehler-item-slice-warten)).

### Eine große Datei: `step.fetch_path()` {#large-file}

```python
path = step.fetch_path(item)     # ein Pfad auf der Platte, für einen Leser, der einen nimmt
```

`fetch` hält die ganze Datei im Speicher, solange die Slice noch Items davon
schuldet, und mehrere Slices eines Prozesses können denselben Bericht zugleich
halten. Für einen Leser, der einen Pfad öffnet (PDFium, pypdf, pdfplumber,
`zipfile`, openpyxl), schreibt `fetch_path` die Datei stattdessen auf die
Platte, einmal je Prozess: Slices und Zeichnungen derselben Datei teilen eine
Kopie, eine Kopie, die niemand hält, bleibt für den nächsten Schritt liegen, und
Kopien, die niemand hält, gehen jenseits von `MPA_PLUGIN_SPOOL_MB` (8.192), die
am längsten unbenutzten zuerst. Das Verzeichnis ist `MPA_PLUGIN_SPOOL_DIR`,
vorgegeben das temporäre Verzeichnis des Systems (`/tmp`, im Chart ein
`emptyDir`). Fortsetzen und Obergrenze gelten wie bei `fetch`.

Eine Kopie liegt unter ihrer Adresse **und** dem `ETag`, mit dem der Kern die
Bytes dahinter benennt, gefragt einmal je Slice mit einem Bereich von einem
Byte: Ein neu installierter Kern unter einem Plugin, das weiterlief, zählt seine
Dateien wieder ab 1, und die alten Bytes dürfen nicht unter der neuen Adresse
ausgeliefert werden. Der Pfad gehört dem Schritt, bis seine Slice kein Item der
Datei mehr schuldet; lesen Sie ihn, schreiben Sie nie hinein.
`step.rendition_path(item, kind)` ist dasselbe für eine Form, die der Kern hält
(oder `None`): So lesen die Seitenschritte des PDF-Plugins die durchsuchbare
Kopie eines 2-GB-Scans. Auch `step.put_rendition` nimmt einen Pfad und streamt
ihn zum Kern.

## Modelle: `step.chat()` und `step.wake_model()`

Ein Plugin **gibt nie selbst ein Modell aus**. Es fragt den Kern:

```python
@plugin.node(kind="transcribe", input_type="mpa/page", model_param="model",
             params={"model": {"type": "model", "default": "…",
                               "affects_output": True}}, text=True)
def transcribe(step, item):
    png = render_page(step.fetch(item), item["locator"]["page_no"])
    answer = step.chat("Transkribiere diese Seite.", images=[png])
    if not answer.ok:
        return Result(outcome="error", error=answer.error)
    return Result(text=answer.text)
```

Warum über den Kern, obwohl ein Plugin selbst einen Endpoint halten könnte:

- **Die Bremse.** Ein Betreiber kann jeden Schritt anhalten, der ein Modell
  ausgibt, damit die GPUs der interaktiven Recherche gehören. Die Bremse kann
  nur anhalten, was sie sieht.
- **Nichts verlässt das Haus.** Bei einem vertraulichen Bestand ist „kein
  Seitenbild erreicht einen externen Dienst" eine Zusage des Kerns, die er vor
  jedem Modellaufruf durchsetzt. Kein Manifest kann sie stellvertretend halten.
- **Eine Konfiguration.** Welcher Dienst welchen Modellnamen bedient und wie
  ein auf null skalierter Dienst geweckt wird, steht einmal im Kern.

Regeln der Tür:

- Der Node muss `model_param` erklären. Der Kern lehnt den Aufruf eines
  Schritts ab, der ein Modell ausgibt, ohne es zu sagen — die Bremse liest
  diese Erklärung, bevor der Schritt verteilt wird.
- `model` ist ohne Angabe der Wert des Modellparameters des Nodes — die
  Auswahl im Editor. Ein Parameter darf auch einen *Modell-Tag* (`@name`)
  nennen, den der Kern beim Aufruf auflöst.
- `images` sind rohe PNG-Bytes. Sie sind die eine Stelle, an der der Contract
  Bytes in einen Anfragerumpf legt (eine eben gezeichnete Seite gibt es sonst
  nirgends), begrenzt durch das Nutzlastlimit des Kerns (32 MB). Schicken Sie
  nur, was ein Modell lesen kann; eine Seite mit 150 dpi ist die vorgesehene
  Größe.
- `structured=True` sagt, dass Sie eine Form erfragen (JSON, eine Id),
  `False` Sprache. Danach wählt der Kern seine Sampling-Vorgabe. Lassen Sie
  `temperature` ungesetzt, außer Sie wollen wirklich eine festgenagelte
  Antwort — Greedy-Decoding ist keine neutrale Einstellung und bringt manche
  Modellfamilien dazu, sich endlos zu wiederholen.
- `num_ctx`, `num_predict` und `timeout` (Vorgabe 600 s) begrenzen den Aufruf.
- Zurück kommt eine `Answer(ok, text, error, duration_s)`. `ok=False` heißt:
  nicht angekommen oder abgelehnt, auch `503`, solange Modelle pausiert sind.
  `ok=True` mit leerem Text heißt: Das Modell hat mit nichts geantwortet —
  meist einen Neuversuch wert.

- Die Tür antwortet, was der Aufruf ausgab (`usage`: je Modell und Dienst die
  Eingabe- und Ausgabe-Token und die Aufrufe), auch bei einer verworfenen
  Antwort. Das SDK rechnet das dem gerade bearbeiteten Item an und schickt
  `X-Mpa-Accounted: item`, damit die Tür den Aufruf nicht ein zweites Mal
  bucht; die Token erreichen die Nutzungsansicht auf der Ergebniszeile des
  Items (siehe [Was ein Item gekostet hat](./contract#was-ein-item-gekostet-hat)).
  Das Abrechnen lässt nie einen Aufruf scheitern.

`step.chat()` weckt einen schlafenden Modelldienst selbst, bevor es
weiterleitet. `step.wake_model(model=None, timeout=420)` ist für den anderen
Fall: Ihre Arbeit erreicht ein Modell **nicht** über diese Tür — Sie schicken
an einen eigenen Dienst, der in Ihrem Auftrag ein Modell ruft. Rufen Sie es
einmal vor einer solchen Slice. Es gibt `False` zurück, wenn der Dienst nicht
hochkommt; dann werfen Sie `HostUnreachable`, denn eine fehlende GPU ist das
Problem der Slice, nicht des Items.
Das Modell hinter einem solchen Dienst gibt Token aus, die der Kern nie sieht:
rechnen Sie sie dem Item mit `charge_tokens(model, service, prompt, completion,
estimated=…)` an — was der Dienst meldet, exakt, sonst eine Schätzung, markiert
mit `estimated=True` (`recognizer_tokens` des PDF-Plugins tut beides für den
PaddleOCR-VL-Parser).

## Renditions

Eine **Rendition** ist die ganze Datei noch einmal in anderer Form: das
durchsuchbare PDF eines Scans, die `.docx` einer Word-97-Datei, eine
PDF-Vorschau einer Tabelle. Sie ist weder Item noch Teil. Eine Rendition hat
eine bloße Art (`kind`), die Sie wählen; der Kern legt sie nicht aus und
liefert, was unter diesem Namen verlangt wird. `searchable` ist die eine Art,
nach der die Plattform selbst fragt.

### Aus einem Schritt aufzeichnen

Ein Schritt, der eine Rendition erzeugt, erklärt sie und gibt sie zurück:

```python
@plugin.node(kind="preview", input_type="mpa/file", renditions=["preview"])
def preview(step, item):
    pdf = render_to_pdf(step.fetch(item))
    ref = step.put_rendition(item, "preview", pdf, "application/pdf")
    return Result(rendition=ref)
```

Zwei Schritte mit Absicht: `put_rendition` legt die Bytes beim Kern ab
(`PUT /api/content/{id}/rendition/{kind}`) und gibt einen Schlüssel zurück;
**aufgezeichnet** wird die Rendition erst, wenn der Kern das Ergebnis des
Schritts anwendet, in derselben Transaktion wie alles andere, was der Schritt
gesagt hat. Scheitert der Schritt nach dem Hochladen, bleibt ein verwaister
Blob, den das Aufräumen einsammelt; die umgekehrte Reihenfolge hinterließe
eine aufgezeichnete Rendition auf Bytes, die niemand abgelegt hat. Ein Node,
der `renditions` nicht erklärt hat, darf keine schreiben.

### Einmal gemacht: `step.derived()`

Brauchen mehrere Schritte dieselbe teure Form — eine Umwandlung durch einen
Helper, eine normalisierte Kopie —, nehmen Sie `derived`:

```python
got = step.derived(item, "docx", lambda raw: convert(raw),
                   media_type=DOCX_MEDIA_TYPE)
data = got.data              # die umgewandelten Bytes
return Result(items=parts_of(data), rendition=got.rendition)
```

1. Hält der Prozess die Form schon (ein Speicher im Arbeitsspeicher, nach
   `content_url` geschlüsselt, `MPA_PLUGIN_DERIVED_CACHE_MB`, Vorgabe 256),
   ist sie die Antwort.
2. Sonst: Hat der Kern für die aktuelle Generation der Datei eine Rendition
   dieser Art, sind deren Bytes die Antwort, und `make` wird nicht gerufen.
3. Sonst läuft `make(datei_bytes)` — einmal, auch wenn mehrere Fäden
   gleichzeitig fragen: Der erste macht sie, die anderen warten an einem Tor.

Nur ein Schritt, dessen Node die Art in `renditions` erklärt, bekommt
`got.rendition` und zeichnet sie auf — **auch** wenn der Kern die Form schon
hatte, denn eine Rendition gehört dem Schritt, der sie aufzeichnet, und der
erste Erzeuger kann mit seinem Run weggeräumt werden. Ein Schritt ohne diese
Erklärung (ein Abbildungsschritt, ein Zeichner) benutzt die Bytes und hält
nichts fest. `got.made` sagt, ob dieser Aufruf die Form gemacht hat.

Für eine Form, die ein Schritt *nutzen kann*, aber nicht braucht, fragen Sie,
ohne sie zu machen:

```python
ocr_copy = step.rendition_of(item, "searchable")   # Bytes oder None, nie gemacht
ocr_copy = step.rendition_path(item, "searchable") # dasselbe, auf der Platte
```

`pdf:blocks_ocr` des PDF-Plugins liest eine gescannte Seite aus der
durchsuchbaren Kopie, wo `pdf:searchable` schon eine gemacht hat, und erkennt
die Seite sonst selbst.

### Auf Wunsch eines Viewers: `plugin.rendition()`

Ein Viewer kann eine Form brauchen, bevor ein Run die Datei erreicht hat —
etwa eine Word-97-Datei, die der Leser im Browser nicht zeichnen kann.
Erklären Sie einen Erzeuger:

```python
@plugin.rendition("docx", media_type=DOCX_MEDIA_TYPE, of=["application/msword"])
def docx_for_viewer(step, item):
    got = step.derived(item, "docx", convert, media_type=DOCX_MEDIA_TYPE)
    return Media(data=got.data, media_type=DOCX_MEDIA_TYPE)
```

`of` nennt die beanspruchten Medientypen, aus denen die Form gemacht wird.
Ein Browser-Modul fragt mit `contentUrl(fileId, { rendition: "docx", make:
true })`; der Kern ruft `POST /rendition` des Beanspruchers mit
`{kind, item}`. Aufgezeichnet wird nichts — das Aufzeichnen gehört dem
Schritt, der sagt, dass er die Form macht —, aber das Ergebnis bleibt im
Prozessspeicher des Plugins, und der Run, der die Datei später erreicht,
wandelt sie nicht noch einmal um.

| Der Erzeuger wirft | Der Kern antwortet |
| --- | --- |
| `HelperRefused` | `422`: Diese Datei lässt sich nicht in die Form bringen |
| `LookupError` | `404` → der Kern liefert die Originaldatei |
| `HostUnreachable` / `HelperUnavailable` | `503` |

### Eine Rendition zurücklesen

`GET /api/content/{id}?rendition=searchable` — für Browser und Plugin
gleichermaßen. Eine Art, die niemand erzeugt hat, wird **mit der Datei**
beantwortet statt mit einem 404, und der Kopf `X-Content-Rendition` sagt, was
ausgeliefert wurde (die Art oder `original`). Ein Viewer, der glaubt, die
durchsuchbare Fassung zu haben, böte sonst eine Suche an, die nichts findet.

## Sonden für Leben und Bereitschaft

| Endpoint | Anmeldung | Antwort |
| --- | --- | --- |
| `GET /healthz` | keine | `{ok, plugins}` — der Prozess läuft, seine Ereignisschleife dreht sich |
| `GET /ready` | Secret | `{ready, capabilities: [{id, ok, detail}]}` — was das Plugin gerade kann |

`/healthz` ist mit Absicht ohne Anmeldung, `async` und leer, damit eine
Orchestrierung eine einfache HTTP-Sonde stellen kann, die auf der
Ereignisschleife beantwortet wird — nicht im Threadpool, in dem `/run` Fäden
minutenlang belegt. Eine Sonde, die hinter der Arbeit ansteht, die sie
überwachen soll, nähme den Pod genau dann aus dem Dienst, wenn er am meisten
zu tun hat. Sie sagt nichts darüber, was das Plugin *kann*; das ist `/ready`,
das eine Einbindung oder ein Programm ansehen darf und hinter dem Secret
bleibt, weil seine Antwort die Bereitstellung beschreibt.

## Secrets

`MPA_PLUGIN_SECRET` teilen sich der Kern und ein Plugin. Der Kern zeigt es bei
jedem Aufruf außer `/healthz` als `X-Plugin-Secret` vor; das Plugin prüft es
in konstanter Zeit und zeigt dasselbe Secret bei jedem Rückruf an den Kern
vor. Ohne die Prüfung könnte alles, was die Adresse des Plugins erreicht, das
Plugin Korpusinhalte mit dessen Berechtigung holen lassen.

Ist kein Secret eingestellt, prüft das SDK nichts — bequem auf einem
Entwicklungsrechner, in einer Bereitstellung nie richtig. Der Kern erkennt am
Secret, welches Plugin ruft; jedes Plugin braucht also sein eigenes.

## Storage-Plugins

Ein Plugin kann auch **Bytes halten**: `plugin.storage(store, accepts=[…])`
mit Regeln über `content_types`, `path_patterns`, Größe und `priority`. Der
Kern verteilt neue Dateien nach den erklärten Regeln, ohne zu fragen;
`placement=` ist ein Rückfall für eine Entscheidung, die sich nicht
aufschreiben lässt. `DirectoryStore` ist ein fertiger Speicher; siehe
`python/plugin-sdk/examples/smallfiles/` für ein Plugin, das kleine Dateien
hält und große ablehnt.
