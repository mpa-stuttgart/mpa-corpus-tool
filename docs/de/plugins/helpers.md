# Helper

Manche Arbeit, die ein Plugin braucht, erledigt am besten ein Programm, das
man nicht ungeschützt an einen vertraulichen Bestand lässt: ein Konverter mit
einem großen C++-Parser, ein Renderer, der öffnet, was eine Datei ihm sagt.
Ein **Helper** ist dieses Programm hinter einer eigenen Tür — ein eigener
Dienst in einem eigenen Container, dem die Bereitstellung **überhaupt kein
Netz** gibt.

```text
   Kern  <----->  Plugin  ------>  Helper
                  (MPA_HOST)       (MPA_HELPER_CONVERT)
                                   kein Egress, kein DNS,
                                   nur vom eigenen Plugin erreichbar
```

Was eine präparierte Datei mit dem Programm anstellt, tut sie in einer Kiste,
die nur die eine Datei hält, die es bekommen hat, und aus der nichts
irgendwohin geschickt werden kann — nicht einmal eine Namensauflösung, mit der
ein übernommener Konverter sonst buchstabieren könnte, was er fand.

Die Unterstützung im SDK steckt in `mpa_plugin_sdk.helpers`. Der erste Helper
des Werkzeugs ist `convert` des Office-Plugins (`python/office-convert`), der
LibreOffice betreibt.

## Der Contract: Bytes hinein, Bytes heraus

| Aufruf | Antwort |
| --- | --- |
| `POST /{op}` mit der Eingabe als Rumpf | `200` mit dem Ergebnis und seinem Medientyp |
| | `422` — die Eingabe ist keine, die dieser Helper macht (Fehler des **Items**) |
| | alles andere — der Helper ist in Not (Problem der **Slice**) |
| `GET /healthz` | `200`, wenn er da ist (`503`, wenn seine eigene Bereitschaftsprüfung scheitert) |

Es gibt kein Secret. Die Tür ist die Network-Policy, und ein Helper hält
keine Berechtigung, die sich zu stehlen lohnte.

## Einen Helper schreiben: `helper_app` und `isolated`

```python
from mpa_plugin_sdk.helpers import Refused, helper_app, isolated, which, workdir

def convert(data: bytes) -> tuple[bytes, str]:
    if not looks_like_word97(data):
        raise Refused("not a Word 97-2003 document")
    with workdir() as tmp:
        root = Path(tmp)
        (root / "in.doc").write_bytes(data)
        ran = isolated([which("soffice"), "--headless", "--convert-to", "docx",
                        "--outdir", str(root), str(root / "in.doc")],
                       cwd=root, timeout=120,
                       memory_bytes=16 * 1024**3,
                       max_file_bytes=512 * 1024**2)
        if ran.timed_out:
            raise Refused("the conversion took too long")
        return (root / "in.docx").read_bytes(), DOCX_MEDIA_TYPE

app = helper_app("convert", {"doc-to-docx": convert},
                 ready_check=lambda: which("soffice") is not None)
```

`helper_app(name, ops, ready_check=None)` baut den ASGI-Dienst:

- Jede Operation nimmt die Eingabe-Bytes und gibt `(ergebnis, medientyp)`
  zurück oder wirft `Refused` (beantwortet mit `422`).
- Operationen laufen in Arbeitsfäden, höchstens `MPA_HELPER_PARALLEL`
  (Vorgabe 2) zugleich; die übrigen warten, statt sich die Speichergrenze zu
  teilen.
- Eingaben über `MPA_HELPER_MAX_BYTES` (Vorgabe 256 MiB) werden mit `413`
  abgelehnt.
- `ready_check` macht `/healthz` zu einem `503`, wenn das Programm fehlt.

`isolated(argv, *, cwd, timeout, memory_bytes=None, env=None,
max_file_bytes=None)` startet das Programm so, wie es ein Helper soll —
allein, kurz, klein:

- eine **leere Umgebung** (nur `PATH`, `HOME`/`TMPDIR` auf das
  Arbeitsverzeichnis, `LANG`), dazu, was Sie in `env` übergeben — kein Secret
  kommt durch Vererbung herein;
- eine **eigene Sitzung**, damit sich der ganze Prozessbaum beenden lässt;
- Grenzen des Kernels für den **Adressraum** (`memory_bytes`) und die Größe
  jeder geschriebenen Datei (`max_file_bytes`);
- eine **Zeitgrenze**, nach der alles beendet wird, was es gestartet hat.

Zurück kommt `Ran(returncode, stdout, stderr, timed_out)`. `workdir()` gibt
ein frisches temporäres Verzeichnis für eine Eingabe, das mit allem darin
entfernt wird; `which(program, env_var="")` findet ein Programm zuerst über
eine ausdrückliche Einstellung, dann über `PATH`.

**Was ein Aufruf gekostet hat.** `isolated` sammelt das Programm mit
`os.wait4` ein und zählt seine CPU-Zeit (User- und System-Zeit, mit den
Kindern, auf die es gewartet hat; ein wegen seiner Zeit getötetes Programm
zählt auch). `helper_app` rechnet den eigenen Thread der Operation hinzu und
antwortet die Summe im Header `X-Mpa-Cpu-Ms`, auch bei einem `422`; `call`
rechnet sie dem Item an, an dem das Plugin gerade arbeitet, sodass `cpu_ms`
des Items die Umwandlung enthält (siehe [Was ein Item gekostet hat](./contract#was-ein-item-gekostet-hat)).

## Einen Helper aus einem Plugin rufen: `call` und `ready`

```python
from mpa_plugin_sdk.helpers import HelperRefused, call

def divide(step, item):
    try:
        docx = call("convert", "doc-to-docx", step.fetch(item))
    except HelperRefused as exc:
        return Result(outcome="error", error=f"nicht umwandelbar: {exc}")
    return Result(items=sections_of(docx))
```

Ein Plugin findet einen Helper **über seinen Namen**, in `MPA_HELPER_<NAME>`
(`MPA_HELPER_CONVERT` für `convert`). Die Bereitstellung setzt die Variable
neben dem Plugin; ein Plugin baut die Adresse nie selbst.
`call(name, op, data, timeout=300, media_type=…)` schickt die Bytes und gibt
das Ergebnis zurück.

| Ausnahme | Bedeutung | Was der Kern (im SDK: Host) tut |
| --- | --- | --- |
| `HelperRefused` (`422`) | Diese Eingabe geht nicht — beschädigt, verschlüsselt, nicht dieses Format | Das **Item** scheitert mit dem Grund |
| `HelperUnavailable` | Keine Adresse eingestellt, nicht erreichbar oder ein anderer Fehler | Eine Unterart von `HostUnreachable`: Die **Slice** geht zurück, der Schritt wird angehalten und später wiederholt, kein Item wird belastet |

Lassen Sie `HelperUnavailable` aus dem Handler heraus; nur so markiert ein
Neustart des Helpers keine guten Dokumente als gescheitert.

Für den Bereitschaftsbericht gibt `ready(name)` `(ok, warum)` zurück:

```python
from mpa_plugin_sdk import helpers

@plugin.readiness
def ready():
    ok, why = helpers.ready("convert")
    return [Capability(id="doc", ok=ok, detail=why)]
```

Zusammen mit `node(requires="doc")` hält der Scheduler den Schritt an,
solange der Helper fehlt, statt ihm Arbeit zu schicken.

## Was ein Helper macht, wird einmal gemacht

Eine Umwandlung ist teuer, und mehrere Schritte brauchen ihr Ergebnis (das
Dokument teilen, seine Abbildungen ausschneiden, eine davon zeichnen, ein
Viewer). Legen Sie den Aufruf in `step.derived` und zeichnen Sie ihn als
Rendition aus dem Schritt auf, der sie erklärt:

```python
@plugin.node(kind="sections", input_type="mpa/file", output_type="section",
             renditions=("docx",), text=True, …)
def sections(step, item):
    got = step.derived(item, "docx",
                       lambda raw: call("convert", "doc-to-docx", raw),
                       media_type=DOCX_MEDIA_TYPE)
    return Result(items=sections_of(got.data), rendition=got.rendition)
```

Der Helper läuft dann einmal je Datei und Generation: spätere Schritte und
der Viewer lesen die aufgezeichnete Rendition. Siehe
[Kern-Dienste](./host-services#renditions).

## Einen Helper bereitstellen

Im Helm-Chart steht ein Helper unter seinem Plugin:

```yaml
plugins:
  office:
    helpers:
      convert:
        enabled: true
        image: { repository: mpa-office-convert, tag: "" }
        port: 8094
```

Das Chart startet ihn als eigenes Deployment mit eigenem Service, setzt
`MPA_HELPER_CONVERT` am Plugin, erlaubt Eingang nur aus den Pods des Plugins,
gibt ihm `egress: []` und nimmt ihn vom DNS-Durchlass aus. Die Images laufen
ohne root, mit schreibgeschützter Wurzel und ohne Capabilities. Ein Test
rendert das Chart und prüft diese Eigenschaften.

Auf einem Entwicklungsrechner läuft der Helper als gewöhnlicher Prozess, und
die Variable wird von Hand gesetzt:

```bash
uv run uvicorn mpa_office_convert:app --port 8094
MPA_HELPER_CONVERT=http://127.0.0.1:8094   # in der Umgebung des Plugins
```

## Durchgearbeitetes Beispiel: `office-convert`

`python/office-convert` (`mpa_office_convert`) wandelt die drei binären
Office-Formate in ihre OOXML-Pakete um:

| Operation | Hinein | Heraus |
| --- | --- | --- |
| `doc-to-docx` | Word 97–2003 | `.docx` |
| `ppt-to-pptx` | PowerPoint 97–2003 | `.pptx` |
| `xls-to-xlsx` | Excel 97–2003 | `.xlsx` |

Entscheidungen, die sich zum Nachmachen lohnen:

- **Eine Operation je Format, und nur dieses Format kommt herein.** Jede
  Operation prüft zuerst die Signatur der Eingabe und lehnt alles andere ab.
- **Der Importfilter wird gesagt, nicht geraten.** LibreOffice erfährt,
  welches Format es liest (Word 97, dann Word 6/95; PowerPoint 97; Excel 97,
  95, 5.0/95), statt die Bytes zu beschnüffeln.
- **Ein frisches Profil je Datei**, in dem keine Makros laufen und keine
  Verknüpfung aktualisiert wird.
- **Das Ergebnis wird geprüft**: Ein Ergebnis, das kein Paket mit dem
  erwarteten Hauptteil ist, ist eine Ablehnung, kein Erfolg.
- **Grenzen aus der Umgebung**: `MPA_CONVERT_TIMEOUT_S` (Vorgabe 120),
  `MPA_CONVERT_MEMORY_MB` (Adressraum, Vorgabe 16384),
  `MPA_CONVERT_OUTPUT_MB` (Vorgabe 512), `MPA_CONVERT_SOFFICE` (Pfad zum
  Programm).

Das Office-Plugin ruft ihn aus seinen teilenden Schritten über `step.derived`,
zeichnet die Renditions `docx`/`pptx`/`xlsx` auf und bietet dieselbe
Umwandlung seinem Viewer über `plugin.rendition(…)` an. Ohne eingestellten
Helper wird eine alte `.doc` ein Fehler-Item, das den fehlenden Konverter
nennt, und jedes andere Format bleibt unberührt.
