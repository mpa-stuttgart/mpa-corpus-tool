# Nutzung je Gruppe

Eine Gruppe sieht, was sie verbraucht: wie viel Platz ihr Bestand einnimmt, wie
viele Token ihre Modelle wofür ausgegeben haben und wie lange die Pipeline für
sie lief — in echter Zeit und summiert über ihre Slices. Die Admins der Gruppe
lesen das auf der Gruppenseite (Reiter **Nutzung**), der globale Admin liest alle
Gruppen nebeneinander unter **Benutzer und Gruppen → Nutzung**. Hier wird nichts
gesteuert; es ist eine Aufzeichnung.

## Zurechnung: die besitzende Gruppe

Alles wird der Gruppe zugerechnet, der ein Projekt **gehört**
(`projects.group_id`). Ein in eine andere Gruppe geteiltes Projekt zählt für seine
Besitzerin, nie für die Gruppe, mit der es geteilt ist, und nie doppelt.
Chat-Uploads gehören keiner Gruppe (`group_id` NULL); sie stehen nur in der
globalen Ansicht, in einer eigenen Zeile. In den Tabellen heißt Gruppe `0` „keine
Gruppe“ und `-1` die Installation als Ganzes (nur beim Speicher).

## Speicher: ein Schnappschuss, exakt

`backend.data.usage.storage` zählt auf einem eigenen Thread, was jede Gruppe hält,
nie auf einer Anfrage. Ein Schnappschuss kommt nach `usage_storage(taken_at,
group_id, kind, bytes, rows)`; die Seite zeigt den neuesten. Der Flusher nimmt
einmal am Tag einen, wenn der letzte älter als 20 Stunden ist, und **Neu zählen**
(`POST …/usage/recount`) nimmt sofort einen; solange er läuft, fragt die Seite
alle paar Sekunden neu.

| Art | Was gezählt wird |
|---|---|
| `originals_platform` | `files.file_size` der Dateien, die die Plattform selbst hält (`storage_plugin = 'builtin'`), ohne Ordner |
| `originals_agent` | dasselbe für Dateien, die ein Verzeichnis-Agent auf seinem eigenen Rechner hält |
| `items`, `item_text`, `file_text`, `statements`, `vectors`, `visual_vectors`, `attributes`, `field_values` | Zeilen und ihre Bytelänge (`octet_length` auf Postgres, `length(CAST … AS BLOB)` auf SQLite), jede über ihr Item zu ihrer Datei und über die Datei zur Gruppe ihres Projekts verbunden |
| `renditions`, `item_blobs` | die Blobs, die `file_renditions.blob_ref` und `items.blob_ref` nennen, gemessen an einer Auflistung des Blob-Speichers (`BlobStore.iter_sizes`: eine S3-Auflistung oder ein Gang durchs Verzeichnis, keine Anfrage je Schlüssel) |

Die Zeile der Installation (`-1`) hält, was keiner Gruppe gehört: die Datenbank
(`pg_database_size`, auf SQLite Seitenzahl mal Seitengröße), den Volltext- und den
Vektorindex (`pg_indexes_size`; auf SQLite die FTS-Tabellen über `dbstat`,
übersprungen, wo SQLite es nicht kennt) und den Blob-Speicher als Ganzes.

All das ist exakt. Eine Zahl ist eine **Schätzung**, und die Seite sagt es: der
Anteil einer Gruppe an den gemeinsamen Indizes, berechnet als ihr Anteil an den
indizierten Zeilen (`report.index_estimate`). Ein Index weiß nicht, wem seine
Zeilen gehören.

## Token: je Aufruf, exakt gezählt

Jede Modellantwort, die eine Zählung trägt, meldet sie an `record.spent(model,
prompt, completion)`: der native und der Compat-Weg von `services.llm` (Chat,
Raw, Streams), der LangChain-Callback an den Recherche-Modellen
(`agentgraph.model.usage_callback`, `stream_usage=True` für Compat), der Embedder
(Ollama und `/v1/embeddings`), der visuelle Embedder und der Reranker. Das Zählen
hält keinen Aufruf auf und lässt keinen scheitern: `spent` schluckt seine eigenen
Fehler.

Für wen ein Aufruf war, sagt der Kontext, in dieser Reihenfolge:

1. **Für das Item eines Plugins gemacht**: die Token reisen mit dem Item (unten)
   und zählen für die Gruppe der eigenen Datei des Items, exakt.
2. **In einem Pipeline-Slice** (`mpa_corpus.usage.current()`) gehen die Token an
   den Slice. Endet er, werden sie nach Anzahl der Items auf die Gruppen seiner
   Dateien verteilt (größter Rest, damit die Summen ganz bleiben), als Zweck
   `pipeline` (oder `demand` für eine Anforderung), mit der Node-Art als Detail und
   der Pipeline-ID. Ein Aufruf der Modelltür, der nicht als der des Items
   markiert ist (ein älteres Plugin-SDK, ein Thread ohne den Kontext des Items),
   findet den Slice wie bisher über seinen `step_key` (`usage.for_step`).
3. **Sonst das innerste `record.spending(purpose, group)`**: der Lead-Agent
   (`research`, bei einem Eval-Turn `eval`, bei einer Spalte des Direktvergleichs
   `comparison`), ein Worker (`worker`), der Stand, die
   Belegprüfung (`verify`), die Korrektur (`mend`), das Fortschrittsbuch, der
   Erzähler, die Statuszeile (`progress`), das Belegranking von `/api/evidence`
   (`evidence`) und ein Bild im Chat (`attachment`). Die Gruppe ist das
   `access.GROUP` des Turns.
4. **Ein Aufruf zur Suchzeit** — das Embedding der Anfrage und der Reranker — ist
   `search` in der Gruppe des umgebenden Bereichs (`record.searching()`), außer im
   Belegranking, das `evidence` bleibt, und in einem Vergleich, der der des
   Vergleichs bleibt (Detail `search`).
5. **Sonst** `other`, in der Gruppe des Fragenden, sonst in keiner.

### Token reisen mit dem Item

Der Modellaufruf eines Plugins erreicht den Kern über HTTP, und bei mehreren
Backend-Repliken muss die, die die Modelltür beantwortet, nicht die sein, die den
Slice rechnet; im Speicher kennt nur diese den Slice. Das Item weiß es: darum
reisen die Token mit ihm, wie seine CPU-Zeit.

- Die Modelltür (`POST /api/plugins/model/chat`) antwortet, was der Aufruf
  ausgab, je Modell und Dienst: `usage: [{model, service, prompt_tokens,
  completion_tokens, calls}]` — auch bei einer verworfenen Antwort
  (`ok: false`), die trotzdem gerechnet wurde. Die Tür merkt sich die Aufrufe mit
  `record.heard`.
- Das Plugin-SDK rechnet das dem gerade bearbeiteten Item an (`tokens.py`, eine
  Kontextvariable wie der CPU-Zähler) und markiert seine Anfrage mit
  `X-Mpa-Accounted: item`; die Tür **bucht dann selbst nichts**. Eine Anfrage
  ohne die Markierung bucht die Tür wie bisher. Ein Aufruf, dessen Antwort das
  Plugin nie erreicht (die Tür warf), bucht die Tür doch selbst
  (`Heard.book_now`): nichts geht verloren, nichts zählt doppelt.
- Die Ergebniszeile des Items trägt die Summe als `tokens` (gescheiterte Items
  eingeschlossen). `executors.remote` gibt sie dem laufenden Slice je **Datei**
  (`Slice.add_for_file`), bevor die Zeile geprüft wird, so zählt auch eine Zeile,
  die der Kern verwirft, was sie ausgab. Der Slice meldet sie als `file_tokens`,
  und der Kern (`slices._account_item_tokens`) bucht jede für die Gruppe ihrer
  Datei — auf der Replik, die den Slice rechnet, exakt, ohne Aufteilung nach
  Items.
- Ein Modell, das der eigene Dienst eines Plugins erreicht, wird ebenso
  angerechnet (`charge_tokens`). `pdf:blocks_vlm` mit der Engine `full` schickt
  die Seite an den Layout-Parser, der jede Region selbst von PaddleOCR-VL lesen
  lässt: `recognizer_tokens` rechnet an, was der Parser meldet (`usage` oder
  `prompt_tokens`/`completion_tokens`, oben oder je Block), sonst eine
  **Schätzung**, markiert als `estimated` (nächster Abschnitt). Ein leerer Dienst
  wird nach dem Modell benannt (`MPA_OPENAI_COMPAT_MODELS`,
  `paddleocr-vl=rag-ocr`).

### Geschätzte Token

`usage_tokens` hält neben `prompt_tokens` und `completion_tokens`, wie viele davon
geschätzt sind (`estimated_prompt_tokens`, `estimated_completion_tokens`, in den
Summen enthalten). Der Bericht trägt `estimated_prompt` und
`estimated_completion` je Zeile und `estimated` je Gruppe; die Seite markiert
eine solche Zahl mit „≈“ und einem Tooltip, der sagt, wie viele geschätzt sind.

Die Schätzung für den PaddleOCR-VL-Erkenner, als Annahmen:

- Ein Aufruf je Region, für die der Parser Inhalt geantwortet hat (eine Region
  ohne Inhalt — ein Bild — wurde nicht gelesen).
- Eingabe-Token je Aufruf: die Bild-Token des Kastens der Region, in Pixeln der
  geschickten Seite, nach der Qwen2-VL-Regel, der der Prozessor von PaddleOCR-VL
  folgt (`preprocessor_config.json`: Patch 14 px, 2×2 zusammengefasst, also ein
  Token je 28×28 px; jede Seite auf ein Vielfaches von 28 gerundet, die Fläche
  unter Erhalt des Seitenverhältnisses in [147.384, 2.822.400] px skaliert), dazu
  12 Token Chat-Vorlage und Aufgaben-Prompt. Den Code des Prozessors haben wir
  nicht gelesen; die Regel ist erschlossen.
- Ausgabe-Token: die geantworteten Zeichen, ein Token je drei.

Aufrufe werden im Speicher je Stunde, Gruppe, Zweck, Detail, Pipeline und Modell
summiert, und ein Flusher-Thread (`backend.data.usage.flush`, alle 60 s) addiert
sie mit einem additiven Upsert in `usage_tokens`. Scheitert das Schreiben, kommen
die Buckets zurück.

**Ein Vergleich ist ein Zweck für sich.** Eine Spalte des Direktvergleichs läuft
als gewöhnlicher Recherche-Turn, aber ihr Thread sagt, was er ist: das Panel
schickt `comparison: true`, wenn der Thread beginnt (`AgentRequest.comparison`;
das Fortsetzen einer gespeicherten Spalte schließt es ein, beides braucht
`require_comparer`), und der State trägt `comparison` für jeden späteren Turn
des Threads. Jeder Node des Graphen läuft im Bereich des Turns
(`graph._accounted`, `turn_spending`): `comparison` mit dem Detail `research`
für den Lead. In einem Bereich mit dem Zweck `comparison` wird jeder darin
geschachtelte Zweck der des Vergleichs, der geschachtelte bleibt als Detail
erhalten (`comparison/worker`, `comparison/stand`, `comparison/verify`,
`comparison/mend`, `comparison/ledger`, `comparison/narrator`,
`comparison/progress`, `comparison/search`). Die Threads, die ein Turn startet —
der Pool der Worker, der Folder des Stands, der Erzähler, die Statuszeile
nebenher, die Pools der Prüfung und der Korrektur —, beginnen ohne den Kontext
des Turns; jeder bekommt deshalb den Bereich des Aufrufers mit, und nur ihn
(`record.carried`); auch die Faltungen einer gespeicherten Spalte, die neu
aufgebaut wird, laufen darin (`engine._rebuild_spending`). Ein Eval-Turn und
ein Recherche-Turn behalten die Namen ihrer Nebenaufrufe.

## Pipeline-Zeit: jeder Slice

Scheduler und Anforderungstür hüllen jeden Slice in `usage.slice_of(…)` und geben
ihn am Ende an den Kern (`Runtime.usage`, Port `ports.Usage.slice_done`):
Pipeline, Run, Node, Art, Step-Key, Ressource, Beginn, Ende und je Datei die
Items, die Wand-Millisekunden und die CPU-Millisekunden, die `step_results` für
sie hält, dazu die CPU, die sein Messer maß und keine Zeile nahm (`cpu_rest_ms`).
Der Kern (`backend.data.usage.slices`) macht daraus zwei Aufzeichnungen:

- `usage_steps(hour, group_id, pipeline_id, kind, demand, …)`: Slices,
  Slice-Millisekunden, Items, die summierten `step_results.ms` mit der Zahl der
  Items, die einen Wert hatten, und die CPU-Millisekunden mit der Zahl der Items,
  die sie abdecken (unten). Ein Slice über mehrere Gruppen teilt seine
  Slice-Millisekunden nach Items auf, wie seine Token.
- `usage_spans(pipeline_id, group_id, started_at, finished_at)`: das Intervall des
  Slices, einmal je Gruppe, für die er rechnete. Der Schreiber verschmilzt ein
  Intervall mit den Zeilen, die es berührt; eine beschäftigte Pipeline hält so
  wenige lange Zeilen statt einer je Slice.

**Laufzeit** ist die Vereinigung der Intervalle (je Pipeline, je Tag, je Gruppe),
auf den Zeitraum zugeschnitten: Slices, die nebeneinander laufen, zählen einmal.
**Slice-Zeit** ist ihre Summe und übersteigt die Laufzeit, sobald sich Slices
überlappen. Beides ist Wanduhrzeit, keines GPU-Zeit.

**CPU** kommt von einem Messer je Slice (`mpa_corpus.cpu.Meter`, die Uhr des
Threads des Slices plus das, was seine Pool-Aufrufe verbrauchten). Jede Zeile in
`step_results` nimmt, was der Messer seit der vorigen gemessen hat; was keine
Zeile nahm — ein Step, der gar keine Zeile in `step_results` schreibt
(`store.item` mit seinen gebündelten Embeddings, `text.chunk`, `text.compose`,
`read.pair`, der Dokumentgraph), ganz, und was irgendein Step nach seiner
letzten Zeile verbraucht —, ist der **Rest**: `runner.run` gibt ihn dem
laufenden Slice, wenn der Step zurückkehrt (`usage.leftover`), der Slice meldet
ihn als `cpu_rest_ms`, und der Kern teilt ihn nach Items auf die Gruppen des
Slices auf (größter Rest, wie die Token) und addiert ihn zu `cpu_ms`. Zeilen
plus Rest sind, was der Messer gemessen hat; nichts zählt doppelt. Bei einem
Step des Kerns selbst hat der Messer alles gesehen, also zählt jedes Item des
Slices als gemessen (`metered`). Der Step eines Plugins zählt nur die Items,
deren Zeilen einen Wert tragen: seine Zeile hält, was das Plugin meldete, plus
das, was der Kern brauchte, um das Ergebnis anzuwenden; meldete das Plugin
nichts, bleibt die Zeile NULL und der Anteil des Kerns geht in den Rest. Die
Seite sagt, für wie viele Items CPU-Zeit gemessen wurde („gemessen für N von M
Elementen“).

## Exakt und geschätzt

| Exakt | Geschätzt oder aufgeteilt |
|---|---|
| Dateigrößen, Zeilenzahlen und Zeilenbytes, Blobgrößen | der Anteil einer Gruppe an einem gemeinsamen Index (nach Zeilen) |
| Token je Aufruf, wie der Dienst sie meldet; die Token eines Plugins je Item | Token, die ein Schritt des Kerns in einem Slice über mehrere Gruppen ausgab, Slice-Zeit und die CPU, die keine Zeile nahm (nach Items aufgeteilt) |
| — | Token eines Modells, das der Dienst eines Plugins erreicht, ohne sie zu melden (markiert `estimated`) |
| Slice-Intervalle, Laufzeit, `step_results.ms` und `cpu_ms` | — |

## Was keiner Gruppe angerechnet wird

Manche Arbeit gehört keiner Gruppe und wird nicht zugerechnet: der Scheduler und
die Durchläufe des Backlogs, Postgres selbst (Vacuum, Indexpflege), das Aufwärmen
eines Modelldienstes, die eigenen Prozesse der Plugins zwischen den Aufrufen und
jeder Modellaufruf außerhalb einer Anfrage und außerhalb eines Slices (er ist
`other` in Gruppe `0`). Ein Aufruf der Modelltür, den ein Plugin nicht als den
seines Items markiert (ein älteres SDK) und der auf einer anderen Replik landet
als der, die seinen Slice rechnet, findet den Slice weiterhin nicht und zählt
dort als `other`. Eine GPU-Schätzung gibt es nicht.

## API

| Route | Wer | Was |
|---|---|---|
| `GET /api/groups/{id}/usage?from=&to=` | die Admins der Gruppe und der globale Admin; eine andere Gruppe ist 404 | Speicher (letzter Schnappschuss), Token und Pipeline-Zeit des Zeitraums |
| `POST /api/groups/{id}/usage/recount` | ebenso | jetzt einen Schnappschuss nehmen |
| `GET /api/admin/usage?from=&to=` | der globale Admin | jede Gruppe, die Chat-Uploads und die Installation |
| `POST /api/admin/usage/recount` | der globale Admin | jetzt einen Schnappschuss nehmen |

`from`/`to` sind ISO-Zeitpunkte (ohne Zone: UTC); ohne Angabe gelten die letzten
sieben Tage, ein Zeitraum, der vor seinem Beginn endet, ist 400, und nichts reicht
hinter die Aufbewahrung zurück. Beide Türen leeren zuerst den Speicher, so enthält
die Seite auch die letzte Minute.

## Aufbewahrung und Konfiguration

`MPA_USAGE_RETENTION_DAYS` (Kern, Standard 400) begrenzt `usage_tokens`,
`usage_steps`, `usage_spans` und `usage_storage`; der Flusher vergisst ältere
Zeilen einmal am Tag. Die vier Tabellen kennt nur der Kern (`db_sqlite.SCHEMA`,
`db_postgres.PG_SCHEMA`); die Engine kennt nur den Port.

## Begründung

**Warum die besitzende Gruppe.** Ein Projekt hat genau eine Besitzerin; es für
jede Gruppe zu zählen, in die es geteilt ist, machte die Summe der Installation
größer als die Installation. Teilen ist Lesen, und Lesen kostet die Besitzerin
nichts, was sie nicht ohnehin bezahlt hätte.

**Warum ein Schnappschuss und keine Live-Zählung.** Jedes Byte der abgeleiteten
Tabellen zu summieren dauert so lange, wie die Tabellen groß sind. „Eine Seite
wartet nicht auf ihre Zahlen“: die Seite zeigt den letzten Schnappschuss mit
seiner Zeit und nimmt einen neuen im Hintergrund.

**Warum die Vereinigung der Intervalle.** „Wie lange lief die Pipeline“ wird in
echter Zeit gefragt. Zwölf Slices gleichzeitig eine Stunde lang sind eine Stunde
Laufzeit und zwölf Stunden Slice-Zeit; beides stimmt, und die Seite zeigt beides.

**Warum Token mit dem Item reisen.** Die Modelltür des Kerns ist eine Tür,
nicht der Slice: mehrere Repliken beantworten sie, und ein Aufruf trägt keinen
Kontext. Das Item ist das eine, was weiß, für wen ein Aufruf war, wo immer er
beantwortet wurde, und seine Ergebniszeile geht ohnehin an die Replik, die den
Slice rechnet. Die Token dorthin zu tragen macht sie je Datei exakt und braucht
keinen gemeinsamen Speicher zwischen Repliken.

**Warum eine Schätzung markiert und nicht weggelassen wird.** Ein Erkenner
hinter einem Dienst meldet nichts, und ihn wegzulassen läse sich als „dieser
Schritt kostet kein Modell“. Eine Schätzung, die sagt, dass sie eine ist, ist die
ehrliche Mitte; wo der Dienst Zählungen meldet, gelten sie.

**Warum die Nutzungsansicht Dauern zeigt.** „Die Oberfläche zeigt keine Dauern“
hält eine Uhr aus der Recherche heraus. Hier ist die Dauer der Gegenstand; die
Nutzungsansicht ist eine Ausnahme neben Pipeline-Editor und Vergleichslabor.

Wächter: `python/app/tests/test_a_group_sees_what_it_uses.py`,
`python/app/tests/test_tokens_travel_with_the_item.py`.
