# Schnellstart

Diese Seite baut das Beispiel `wordcount` aus
`python/plugin-sdk/examples/wordcount/` Schritt für Schritt nach. Es teilt
den Text einer Datei in Absätze und zählt die Wörter darin — mit Absicht
banal: Es zeigt den Contract, nicht die Arbeit. Am Ende läuft ein Plugin als
eigener Dienst, ist bei einem Entwicklungs-Backend registriert, seine zwei
Schritte stehen im Pipeline-Editor, und im Browser zeigt ein Viewer seine
Dateien.

## 1. Aufbau

```text
examples/wordcount/
  plugin.py   der Dienst: Manifest, zwei Nodes, Dateityp, UI-Anmeldung
  ui.js       das Browser-Modul — schlichtes ESM, ohne Bauschritt
  ui.css      sein Stylesheet, eingefärbt mit den CSS-Variablen des Hosts
```

Ein echtes Plugin ist meist ein Python-Paket mit einer `service.py`, die
`app` bereitstellt, und einem eigenen npm-Paket für die UI, das in das
Python-Paket hinein baut (siehe [Plugin-UIs](./ui)). Für den Schnellstart
reicht eine Datei.

Installieren Sie das SDK mit seinem ASGI-Extra (FastAPI) und einen
ASGI-Server, aus einem Checkout des Repositorys:

```bash
uv pip install -e "python/plugin-sdk[asgi]" uvicorn
```

Der Dispatcher des SDK (`mpa_plugin_sdk.dispatch`) hat gar keine Abhängigkeiten;
FastAPI braucht nur `asgi_app`.

## 2. Identität und Version

```python
from pathlib import Path

from mpa_plugin_sdk import Made, Plugin, Result, asgi_app

HERE = Path(__file__).resolve().parent

plugin = Plugin(
    id="wordcount",
    # Bump this whenever what a node DOES changes.
    version="2026-08-22.1",
    name={"de": "Wortzähler", "en-US": "Word count"},
)
```

Die `id` darf weder `:` noch `/` noch `@` enthalten — diese Zeichen trennen
ein Plugin von seinen Beiträgen, und das Trennen übernimmt der Kern (im SDK:
Host). Die `version` geht in den Fingerprint jedes Schritts ein, der auf den
Nodes dieses Plugins aufbaut (außer ein Node nennt eine eigene, siehe
[Versionen und Fingerprints](./contract#versionen-und-fingerprints)). Üblich
ist ein Datum mit Zähler.

## 3. Ein Inhaltstyp

```python
plugin.content_type(
    id="paragraph",
    parent="mpa/file",                 # somebody else's type, written in full
    name={"de": "Absatz", "en-US": "Paragraph"},
    locator={"index": "int"},          # the address a viewer navigates to
)
```

`id` ist ein bloßer Name; der Kern registriert ihn als `wordcount/paragraph`.
Der Locator erklärt die Schlüssel, die die Adresse eines Items haben darf —
der Kern prüft jedes Item dagegen, bevor er schreibt.

## 4. Ein Node, der eine Datei teilt

```python
@plugin.node(kind="split", input_type="mpa/file", output_type="paragraph",
             group="ingest",
             params={"min_chars": {"type": "int", "default": 1,
                                   "affects_output": True}})
def split(step, item):
    """One file in, its paragraphs out."""
    text = step.fetch(item).decode("utf-8", errors="replace")
    minimum = int(step.params.get("min_chars") or 1)
    made = [
        Made(text=part.strip(), locator={"index": index},
             meta={"words": len(part.split())})
        for index, part in enumerate(text.split("\n\n"))
        if len(part.strip()) >= minimum
    ]
    return Result(outcome="out", items=made)
```

Worauf es ankommt:

- `step.fetch(item)` holt die Bytes **über den Kern**, mit der `content_url`
  des Items und dem Secret des Plugins. Die Anfrage trägt nie Bytes.
- Jedes `Made` wird ein Item vom Typ `wordcount/paragraph`. Ids, Positionen
  und Elternteil vergibt der Kern; das Plugin sagt nur Text, Locator und Meta.
- `params` erscheinen auf der Karte des Nodes im Editor. `affects_output: True`
  heißt, dass der Parameter in den Fingerprint eingeht — ihn zu ändern rechnet
  neu.
- `group` legt die Gruppe in der Palette des Editors fest (`ingest`,
  `detect`, `model`, `flow`).

## 5. Ein Node über die Teile

```python
@plugin.node(kind="count", input_type="paragraph",
             params={"model": {"type": "model", "default": "",
                               "affects_output": False}})
def count(step, item):
    """One paragraph in, a sentence about it out."""
    words = int((item.get("meta") or {}).get("words") or 0)
    if not words:
        return None            # nothing to say — the host leaves it pending
    return Result(text=f"{words} Wörter", locator=item.get("locator") or {},
                  detail={"words": words})
```

`input_type="paragraph"` verweist bloß auf den eigenen Typ des Plugins.
`None` ist eine legitime Antwort: Das Item bleibt offen, statt mit nichts
Getanem abgeschlossen zu werden.

## 6. Dateityp und UI

```python
plugin.ui(module=HERE / "ui.js", styles=HERE / "ui.css")

plugin.file_type(
    media_type="text/plain",
    extensions=[".txt", ".md"],
    name={"de": "Textdatei", "en-US": "Text file"},
    icon='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" …>…</svg>',
)

app = asgi_app(plugin)
```

`file_type` beansprucht den Medientyp für dieses Plugin. Das Symbol ist ein
SVG-String, den der Kern vor dem Einbetten bereinigt; verwenden Sie Formen,
eine `viewBox` und `currentColor`. Ein Plugin, das seine Dateien teilt, sollte
auch sagen, worin: `subdivides="paragraph"` lässt den Kern vor einem Lauf
prüfen, ob ein Zweig der Pipeline die Teile erzeugt (das Beispiel lässt es der
Kürze halber weg).

`plugin.ui()` zeigt auf Dateien auf der Platte; `asgi_app` liefert sie aus,
und der Kern reicht sie unter seiner eigenen Origin durch. Die UI behandelt
[Plugin-UIs](./ui).

## 7. Starten

```bash
cd python/plugin-sdk/examples/wordcount
MPA_HOST=http://localhost:8040 MPA_PLUGIN_SECRET=s3cret \
    uv run uvicorn plugin:app --port 8090
```

`MPA_HOST` ist die API-Adresse des Backends (8040 ist der Standardport des
Entwicklungsskripts). Prüfen Sie den Dienst:

```bash
curl -s localhost:8090/healthz                       # ohne Secret
curl -s -H "X-Plugin-Secret: s3cret" localhost:8090/ | python -m json.tool
```

Der zweite Aufruf liefert das Manifest. Sehen Sie sich `analysis.nodes` und
`presentation` an — das ist alles, was der Kern je über Ihr Plugin erfährt.

## 8. Beim Entwicklungs-Backend registrieren

Tragen Sie das Plugin in die Umgebung des Backends ein (die
Entwicklungsinstanz hält sie in `.env`):

```bash
MPA_PLUGINS="pdf=http://127.0.0.1:8091,image=…,office=…,wordcount=http://localhost:8090"
MPA_PLUGIN_SECRETS="pdf=dev,image=dev,office=dev,wordcount=s3cret"
```

Starten Sie dann das Backend neu: Der Kern liest Manifeste beim Start. Sein
Log sagt, ob das Plugin freigeschaltet oder warum es abgelehnt wurde; ein
Admin sieht Zustand, Grund und Fähigkeiten jedes Plugins auch unter
`GET /api/plugins/status`.

::: tip Reihenfolge beim Start
Starten Sie das Plugin vor dem Backend. Ein Plugin, das noch nie erreicht
wurde, gilt als nicht erreichbar, und seine Nodes fehlen bis zum nächsten
Start; ein Plugin, dessen Manifest schon einmal gespeichert wurde, wird aus
dem Speicher freigeschaltet, und nur seine Schritte warten.
:::

## 9. Im Pipeline-Editor sehen

Öffnen Sie den Pipeline-Editor als Admin. Die Palette enthält jetzt
**`wordcount:split`** und **`wordcount:count`** neben den eingebauten
Schritten — der Editor zeichnet keinen Unterschied.

Damit Dateien fließen:

1. Laden Sie eine `.txt`- oder `.md`-Datei in ein Projekt. Die Hochladetür
   fragt den Beansprucher der Endung, also wird die Datei als `text/plain`
   eingetragen.
2. Verbinden Sie in einer Pipeline eine Dateiquelle mit `wordcount:split`,
   dann `wordcount:split` mit `wordcount:count`, und veröffentlichen Sie die
   Absätze mit einem `store.item`-Schritt, wenn sie durchsuchbar sein sollen.
3. Speichern Sie den Entwurf in seinen Run (oder starten Sie einen neuen
   Run). Der Scheduler schickt Slices an `POST /run`; die Laufansicht zeigt
   die Zahlen je Schritt und für ein gescheitertes Item den Satz aus
   `Result.error`.

Öffnen Sie die hochgeladene Datei auf der Werkbank: Der Viewer aus `ui.js`
listet ihre Absätze, jeden mit Wortzahl und Zitier-Knopf.

## 10. Etwas ändern

Ändern Sie den Split-Handler — etwa so, dass er an einfachen Zeilenumbrüchen
teilt — und starten Sie das Plugin neu, **ohne** die Version zu ändern. Das
Backend lehnt ein Manifest nur ab, wenn sich das Manifest geändert hat; eine
Änderung allein am Code ist nicht erkennbar, und genau deshalb müssen Sie die
Version selbst anheben:

```python
plugin = Plugin(id="wordcount", version="2026-08-22.2", …)
```

Beim nächsten Start des Backends bekommt jeder Schritt auf `wordcount`-Nodes
einen neuen Fingerprint und wird neu gerechnet. Soll nur der geänderte
Schritt neu rechnen, geben Sie jedem Node eine eigene `version=` — siehe
[Der Plugin-Contract](./contract#versionen-und-fingerprints).

## Testen ohne den Kern

Ein Handler ist eine gewöhnliche Funktion. Rufen Sie ihn mit einem `Step` und
einem Item-Dict auf:

```python
from mpa_plugin_sdk import Step

step = Step(kind="count", step_key="", params={}, input_type="paragraph",
            output_type="")
assert count(step, {"id": 1, "meta": {"words": 3}}).text == "3 Wörter"
```

`plugin.run(request)` rechnet eine ganze Slice so, wie `/run` es täte, und
`dispatch(plugins, plugin_id, path, …)` ist die rahmenwerksfreie Funktion hinter
jedem Endpoint. Der Ende-zu-Ende-Test des Repositorys
(`python/app/tests/test_plugin_end_to_end.py`) startet dieses Beispiel und
den Kern über echte Sockets.
