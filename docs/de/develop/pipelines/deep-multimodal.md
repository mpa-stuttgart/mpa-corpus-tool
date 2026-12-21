# Tiefes multimodales RAG

Das aufwendige unter den Verfahren, die der Verfahrensbericht nebeneinanderstellt: dieselbe Suche wie beim [Text-RAG](text-rag) — Stichwort und Vektor, Fusion, Reranker, Antwortmodell —, aber der Korpus weiß vorher mehr. Jede Seite, jedes Diagramm, jede Tabelle und jedes Foto ist mit der vollen Fähigkeit eines großen Sehmodells gelesen: Achsen, Kurvenwerte, Tabellenzellen, Aufbau, Befunde auf Fotos. Diese Datei ist **generiert** — aus `tools/seed_deep_multimodal_pipeline.py`, Prosa und Graph aus demselben Skript, damit beides nicht auseinanderläuft.

## Das Verfahren in einem Absatz

Der Seitentext bleibt, was er ist: die Textebene der PDF, bei Scans die OCR (Tesseract je Block, PaddleOCR-VL für die schwach gelesenen Seiten, Tesseract auch für die durchsuchbare Kopie). Kein Modell überschreibt ihn — das gilt in jeder Pipeline und hier erst recht, weil `1.4301` gegen `1.4310` zwei Stähle sind. Was das Sehmodell dazu sagt, wird ein **eigenes Item neben dem Text** (`mpa/analysis`, „Tiefenlesung“): Markdown unter festen Überschriften — Aufbau, Tabellen, Diagramme mit Ablesegenauigkeit, Fotos, Bezüge, Unsicher —, gestützt auf den Seitentext als verbindliche Quelle jeder Zahl. Die Tiefenlesung wird wie eine Seite veröffentlicht und eingebettet; ein Treffer darin wird an der Seite gemeldet und öffnet die Seite. Dazu kommen die Belegstellen des Dokumentgraphen (das tiefe Modell verbindet die Blöcke, die Maschine setzt die Einheiten zusammen), Bildvektoren für jede Seite und jeden Crop, und je Abbildung eine tiefe Lesung des Crops nach derselben Regel.

## Was vorab berechnet wird

| Was | Knoten | Modell | Umfang (Aspect) |
|---|---|---|---|
| Seiten teilen, Textebene lesen | `pdf:extract`, `pdf:layout_route`, `pdf:blocks` | — | alle Stufen |
| Scan-Seiten blockweise lesen | `pdf:blocks_ocr` | Tesseract | alle Stufen |
| Schwache Scan-Seiten noch einmal lesen | `pdf:blocks_vlm` | `paddleocr-vl` | standard, full |
| Durchsuchbare Kopie eines Scans | `pdf:route` → `pdf:searchable` | Tesseract | alle Stufen |
| Seitentext veröffentlichen, Seitenvektor | `store.item` | `qwen3-embedding:8b-fp16` | Text: alle Stufen; Vektor: standard, full |
| Metadaten | `llm.extract` → `attr.derive` → `store.attributes` | `qwen3.8-27b-int4` | folgt den Merkmalen (alle Stufen) |
| Blöcke semantisch verknüpfen | `docgraph.link` | `qwen3.8-27b-fp8` (sieht das Seitenbild) | full |
| Belegstellen zusammensetzen und einbetten | `docgraph.assemble`, `embed.evidence` | `qwen3-embedding:8b-fp16` | full |
| **Seite tief lesen** | `vision.analyze` → `store.item` | `qwen3.8-27b-fp8`, Vektor `qwen3-embedding:8b-fp16` | full |
| Seitenbild einbetten | `embed.visual` | `qwen3-vl-embedding-8b` | full |
| Abbildungen und Tabellen finden | `pdf:gate` → `pdf:figures` | — | folgt den Abnehmern |
| Struktur einer Abbildung (Achsen, Zellen) | `vision.structure` | `paddleocr-vl` | full |
| **Abbildung tief lesen** | `vision.describe` (eigener Prompt, 800 Token) → `store.item` | `qwen3.8-27b-fp8`, Vektor `qwen3-embedding:8b-fp16` | full |
| Abbildung als Bild einbetten | `embed.visual` | `qwen3-vl-embedding-8b` | full |
| Bilddateien (Image-Plugin) | `image:extract` → `vision.describe` → `store.item`, `embed.visual` | `qwen3.8-27b-fp8`, `qwen3-embedding:8b-fp16`, `qwen3-vl-embedding-8b` | full |

Ein Vorhaben auf Stufe `full` (oder `*`) bekommt alles; auf `standard` läuft die Pipeline als Text-RAG (Seitentext, Seitenvektor, Metadaten, durchsuchbare Kopie, PaddleOCR-VL für schwache Scan-Seiten), Abbildungen und Tiefenlesungen gibt es dann nicht; auf `minimal` als reiner Text mit Metadaten, ohne jedes Modell, das ein Bild ansieht. Die tiefen Schritte sind gedeckelt, damit ein Bericht, für den niemand die teure Lesung bestellt hat, sie nicht bekommt — und damit ein Vergleich der Verfahren auf einem Vorhaben mit `full` läuft.

## Zur Fragezeit

Suchmodus `hybrid`: die tolerante Stichwortsuche über den Seitentext, ein Stichwort-Arm je Tiefenlesungstyp (der Treffer wird an der Seite gemeldet), ein Vektor-Arm je Kanal — Seiten, Tiefenlesungen, Belegstellen —, dazu die Bildvektoren der Seiten; alles über RRF auf die Adresse der Seite fusioniert. Hinter der Fusion ordnet der Cross-Encoder `qwen3-reranker-8b` die 30 besten Kandidaten neu; er liest bei einem Treffer aus einer Tiefenlesung zuerst die Wörter, die getroffen haben, dann den Seitenanfang. Die Abbildungssuche fusioniert Stichwort, Text- und Bildvektor je Crop und ordnet mit dem multimodalen Reranker `qwen3-vl-reranker-8b` neu, der den Crop selbst sieht (gezeichnet durch das PDF-Plugin, `visuals.png`). Das Antwortmodell gehört nicht zur Pipeline: es wird für die Recherche gewählt und ist für alle Verfahren dasselbe.

## Modelle und Dienste

Die Namen im Werkzeug bildet `MPA_OPENAI_COMPAT_MODELS` auf die Modelldienste ab; die Dienstnamen in der Tabelle sind Beispiele einer Bereitstellung.

| Rolle | Name im Werkzeug | Dienst (Beispiel) |
|---|---|---|
| tiefes Dokument-Sehmodell | `qwen3.8-27b-fp8` | vLLM `qwen38-vision-server` (Qwen/Qwen3.8-27B-FP8, Apache 2.0) |
| multimodaler Reranker | `qwen3-vl-reranker-8b` | vLLM Pooling-Runner `qwen3-vl-reranker-server` (Qwen/Qwen3-VL-Reranker-8B, Apache 2.0) |
| Text-Reranker | `qwen3-reranker-8b` | vLLM `qwen3-reranker-server` |
| Bild-Embedding | `qwen3-vl-embedding-8b` | vLLM `qwen3-vl-embed-server` (Ein-Vektor-Modell, passt zu `item_visual_vectors`) |
| Text-Embedding | `qwen3-embedding:8b-fp16` | Ollama-Tag oder ein abgebildeter vLLM-Dienst |
| Metadaten | `qwen3.8-27b-int4` | vLLM `qwen38-chat-server` (das Chat-Modell) |
| Block-OCR, Strukturextraktion | `paddleocr-vl` | vLLM `paddleocr-vl-server` + Parser |

Warum Qwen3.8-27B in FP8 und kein „40+ B“-Modell: eine Durchsicht des Stands der Technik zeigte, dass die aktuelle Modellgeneration die Größenmarke überholt hat — Qwen3.5-27B schlägt Qwen3-VL-235B auf jeder Dokumentspalte, und Qwen3.8-27B ist mit OmniDocBench 1.5 = 91,1 und CharXiv-RQ = 83,7 das stärkste offene Modell, das auf eine A100 80 GB passt; FP8 lädt auf der A100 als W8A16 (nahezu verlustfrei). Das einzige ≥ 40-B-Modell auf einer Karte (Qwen3.5-122B-A10B, GPTQ-Int4) ist auf Dokumenten schwächer und lässt für ganzseitige Bilder zu wenig KV-Platz. Der Chat bleibt auf `qwen3.8-27b-int4`, die Tiefenlesung bekommt ihren eigenen Dienst auf eigener Karte, damit sich beide nicht die Karte streitig machen.

## Was das kostet

Beispielkorpus: rund 10.000 Seiten und rund 12.000 erkannte Abbildungen und Tabellen. Je Aufruf ein Bild (~1.600 Token in der Prompt-Schätzung des Werkzeugs) plus Seitentext und Anweisung im Prompt; die Ausgabe ist begrenzt (`max_tokens`).

| Schritt | Aufrufe | Ausgabe-Token | Prompt-Token (ca.) | Stunden bei 400 tok/s Ausgabe |
|---|---|---|---|---|
| `vision.analyze` (Seiten) | 10.000 | 15,0 M | 38,0 M | 10,4 |
| `vision.describe` (Crops) | 12.000 | 9,6 M | 33,6 M | 6,7 |
| `docgraph.link` (Seiten) | 10.000 | 6,0 M | 36,0 M | 4,2 |
| **Summe tiefes VLM** | | **30,6 M** | **107,6 M** | **21** |

Die 400 tok/s sind eine **Annahme** über den Durchsatz des FP8-Dienstes unter Batch-Last (`--max-num-seqs 8`); gemessen ist nur der Einzelstrom der INT4-Variante mit MTP (105 tok/s). Bei 105 tok/s Einzelstrom wären es rund 81 Stunden, dazu das Prefill der Bilder (der Bildencoder ist der teurere Teil eines Seitenaufrufs und in der Tabelle nicht enthalten). Die Einbettungen (`qwen3-embedding:8b-fp16` über Seiten, Tiefenlesungen, Belegstellen und Crops; `qwen3-vl-embedding-8b` über 22.000 Bilder, je Bild ein Aufruf) kosten daneben Stunden, keine Tage.

## Bewusst weggelassen

- Eine Prüfkaskade (`llm.classify`, `llm.review`, `llm.crosscheck`, `human.review`): sie ist Qualitätskontrolle der Beschreibung, kein Teil des Retrievals, und sie würde die Verfahren um eine Variable unterscheiden, die nichts mit „tief lesen“ zu tun hat.
- Multi-Vektor-Retriever (Late Interaction: VultronRetrieverPrime, ViDoRe v3 Platz 1): brauchen einen anderen Index als `item_visual_vectors` (ein Vektor je Item) und sind hier außer Reichweite; `qwen3-vl-embedding-8b` ist das stärkste verfügbare Ein-Vektor-Modell.
- Ein Neuschreiben des Seitentexts durch das Sehmodell: ein Modell, das ganze Seiten neu schreibt, kann Ziffern unbemerkt verändern; der Seitentext bleibt deshalb die Textebene oder die OCR.

## Erzeugen und importieren

```bash
uv run python tools/seed_deep_multimodal_pipeline.py --start --activate \
    --export docs/de/develop/pipelines/deep-multimodal.md
# ohne laufende Bereitstellung, nur Graph und Dokument:
uv run python tools/seed_deep_multimodal_pipeline.py --offline \
    --export docs/de/develop/pipelines/deep-multimodal.md
```

Voraussetzungen: die Modelldienste laufen und stehen in `MPA_OPENAI_COMPAT_MODELS`, `qwen3-embedding:8b-fp16` ist verfügbar. Der JSON-Block am Ende lässt sich auch mit `tools/export_pipeline.py --import` einlesen; die Fingerabdrücke werden dabei gegen die mitgelieferten geprüft. Was unten folgt, ist der Export des Index in der Form `mpa.pipeline/1`.

---

## Pipeline „Tiefes multimodales RAG"

Jede Seite, jedes Diagramm, jede Tabelle und jedes Foto mit dem stärksten Dokument-Sehmodell auf einer A100 in der Tiefe gelesen: die Tiefenlesung als eigenes Item neben dem verbindlichen Seitentext, Belegstellen, Bildvektoren für Seiten und Abbildungen, Cross-Encoder und multimodaler Reranker hinter der Fusion

Export aus dem Index (Format `mpa.pipeline/1`). Suchmodus `hybrid`, 32 Knoten, 41 Kanten.

Diese Datei ist **generiert** — Quelle ist der Index, nicht umgekehrt. Neu erzeugen mit:

```bash
uv run python tools/export_pipeline.py --name "Tiefes multimodales RAG" -o <datei>
```

Benötigte Modelle am Orchestrator: `paddleocr-vl`, `qwen3-embedding:8b-fp16`, `qwen3-vl-embedding-8b`, `qwen3.8-27b-fp8`, `qwen3.8-27b-int4`.

## Import

Zwei Wege, beide erwarten den JSON-Block am Ende dieser Datei:

1. **In dieser Anwendung** — legt die Pipeline an oder ersetzt den Graphen einer gleichnamigen:

   ```bash
   uv run python tools/export_pipeline.py --import <datei> [--name NAME] [--activate]
   ```

2. **Über die API** — `POST /api/admin/pipelines` mit `{name, description, retrieval, nodes, edges}` aus dem Block (`step_key` und `exported_at` weglassen, beide sind abgeleitet).

Die Fingerabdrücke werden beim Import neu gerechnet und gegen die mitgelieferten geprüft. Stimmen sie überein, teilt die importierte Pipeline die vorhandenen Ergebnisse; weicht einer ab, unterscheiden sich die Knoten-Vorgaben der beiden Installationen und der Schritt rechnet neu.

## Ablauf

In Abhängigkeitsreihenfolge. Nicht gesetzte Parameter laufen auf der Vorgabe des Knotentyps (siehe Knotentypen).

| # | Knoten | Typ | Beschriftung | Umfang | Gesetzte Parameter |
|---|---|---|---|---|---|
| 1 | `source` | `source.documents` | — | — | — |
| 2 | `kind` | `route.file` | Dateiart | — | `rules` = [{"id": "pdf", "field": "plugin", "op": "==", "value": "pdf"}, {"id": "image", "field": "… |
| 3 | `name` | `attr.regex` | — | — | — |
| 4 | `divide_page` | `pdf:extract` | Seiten | — | — |
| 5 | `divide_picture` | `image:extract` | Bild als Ganzes | — | — |
| 6 | `route_pdf` | `pdf:route` | Textebene oder Scan? | — | — |
| 7 | `register` | `attr.lookup` | — | — | — |
| 8 | `embed_page_visual` | `embed.visual` | Seitenbilder einbetten | full | `model` = "qwen3-vl-embedding-8b" |
| 9 | `gate_page` | `pdf:gate` | Hat die Seite Grafik? | — | — |
| 10 | `pages_page` | `pdf:layout_route` | Textebene brauchbar? | — | — |
| 11 | `describe_picture` | `vision.describe` | Bild tief lesen (tiefes VLM) | full | `max_tokens` = 800, `model` = "qwen3.8-27b-fp8", `prompt` = "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} Analysiere sie vollst… |
| 12 | `embed_picture_visual` | `embed.visual` | Bilder als Bild einbetten | full | `model` = "qwen3-vl-embedding-8b" |
| 13 | `ocr_pdf` | `pdf:searchable` | Durchsuchbare Fassung (OCR) | minimal, standard, full | — |
| 14 | `detect_figure` | `pdf:figures` | Abbildungen und Tabellen | — | — |
| 15 | `blocks_native` | `pdf:blocks` | Blöcke aus der Textebene | — | — |
| 16 | `blocks_ocr` | `pdf:blocks_ocr` | Blöcke per Tesseract (Scan-Seiten) | minimal, standard, full | — |
| 17 | `project_picture` | `store.item` | Bilder veröffentlichen | text: full; vector: full | `model` = "qwen3-embedding:8b-fp16" |
| 18 | `embed_figure_visual` | `embed.visual` | Abbildungen als Bild einbetten | full | `model` = "qwen3-vl-embedding-8b" |
| 19 | `structure_figure` | `vision.structure` | Strukturextraktion (PaddleOCR-VL) | full | `model` = "paddleocr-vl" |
| 20 | `blocks_vlm` | `pdf:blocks_vlm` | Blöcke per PaddleOCR-VL (schwache Scan-Seiten) | standard, full | `model` = "paddleocr-vl" |
| 21 | `compose_page` | `text.compose` | Textfassung der Seite | — | — |
| 22 | `analyze_page` | `vision.analyze` | Seite tief lesen (tiefes VLM) | full | `max_tokens` = 1500, `model` = "qwen3.8-27b-fp8" |
| 23 | `describe_figure` | `vision.describe` | Abbildung tief lesen (tiefes VLM) | full | `max_tokens` = 800, `model` = "qwen3.8-27b-fp8", `prompt` = "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} Analysiere sie vollst… |
| 24 | `link_page` | `docgraph.link` | Blöcke semantisch verknüpfen (tiefes VLM) | full | `model` = "qwen3.8-27b-fp8" |
| 25 | `meta_page` | `llm.extract` | Metadaten | — | `ask` = [{"field": "customer", "type": "string", "describe": "Auftraggeber/Kunde (Firma oder Inst…, `model` = "qwen3.8-27b-int4" |
| 26 | `project_page` | `store.item` | Seiten veröffentlichen | text: minimal, standard, full; vector: standard, full | `model` = "qwen3-embedding:8b-fp16" |
| 27 | `project_analysis` | `store.item` | Tiefenlesungen veröffentlichen | text: full; vector: full | `model` = "qwen3-embedding:8b-fp16" |
| 28 | `project_figure` | `store.item` | Abbildungen veröffentlichen | text: full; vector: full | `model` = "qwen3-embedding:8b-fp16" |
| 29 | `assemble` | `docgraph.assemble` | Belegstellen | — | — |
| 30 | `derive` | `attr.derive` | — | — | `derivations` = [{"to": "year", "op": "year", "from": "test_date"}] |
| 31 | `embed_evidence` | `embed.evidence` | Belegstellen einbetten | full | `model` = "qwen3-embedding:8b-fp16" |
| 32 | `attributes` | `store.attributes` | Merkmale übernehmen | minimal, standard, full | `fields` = [{"id": "customer", "type": "string", "name_de": "Kunde", "name_en": "Customer", "aliases… |

## Kanten

`Ausgang` ist der Port des Quellknotens; `Eingang` der Port des Zielknotens — `in` bringt die Elemente, `text` den Elementtext.

| Von | Ausgang | Nach | Eingang | Vorrang |
|---|---|---|---|---|
| `source` | `out` | `kind` | `in` | — |
| `source` | `out` | `name` | `in` | — |
| `kind` | `image` | `divide_picture` | `in` | — |
| `kind` | `pdf` | `divide_page` | `in` | — |
| `kind` | `pdf` | `meta_page` | `in` | — |
| `kind` | `pdf` | `route_pdf` | `in` | — |
| `name` | `out` | `attributes` | `in` | — |
| `name` | `out` | `register` | `in` | — |
| `divide_page` | `empty` | `pages_page` | `in` | — |
| `divide_page` | `out` | `analyze_page` | `in` | — |
| `divide_page` | `out` | `embed_page_visual` | `in` | — |
| `divide_page` | `out` | `gate_page` | `in` | — |
| `divide_page` | `out` | `pages_page` | `in` | — |
| `divide_picture` | `out` | `describe_picture` | `in` | — |
| `divide_picture` | `out` | `embed_picture_visual` | `in` | — |
| `route_pdf` | `scan` | `ocr_pdf` | `in` | — |
| `register` | `out` | `attributes` | `in` | — |
| `gate_page` | `has_graphics` | `detect_figure` | `in` | — |
| `pages_page` | `native` | `blocks_native` | `in` | — |
| `pages_page` | `vlm` | `blocks_ocr` | `in` | — |
| `describe_picture` | `out` | `project_picture` | `text` | — |
| `detect_figure` | `out` | `embed_figure_visual` | `in` | — |
| `detect_figure` | `out` | `structure_figure` | `in` | — |
| `blocks_native` | `out` | `compose_page` | `text` | — |
| `blocks_ocr` | `empty` | `blocks_vlm` | `in` | — |
| `blocks_ocr` | `out` | `compose_page` | `text` | — |
| `blocks_ocr` | `weak` | `blocks_vlm` | `in` | — |
| `blocks_ocr` | `weak` | `compose_page` | `text` | — |
| `structure_figure` | `out` | `describe_figure` | `in` | — |
| `blocks_vlm` | `out` | `compose_page` | `text` | 1 |
| `compose_page` | `out` | `analyze_page` | `text` | — |
| `compose_page` | `out` | `describe_figure` | `text` | — |
| `compose_page` | `out` | `link_page` | `in` | — |
| `compose_page` | `out` | `meta_page` | `text` | — |
| `compose_page` | `out` | `project_page` | `text` | — |
| `analyze_page` | `out` | `project_analysis` | `text` | — |
| `describe_figure` | `out` | `project_figure` | `text` | — |
| `link_page` | `out` | `assemble` | `in` | — |
| `meta_page` | `out` | `derive` | `in` | — |
| `assemble` | `out` | `embed_evidence` | `in` | — |
| `derive` | `out` | `attributes` | `in` | — |

## Knotentypen

Nur die hier verwendeten. „Fingerabdruck" = der Parameter geht in den `step_key` ein, ändert ihn also und erzwingt Neuberechnung.

### `attr.derive`

Gruppe `detect`, Inhaltstyp `mpa/file`.

Eingänge: `in` · Ausgänge: `out`, `unmatched`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `derivations` | derivations | [] | ja |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `attr.lookup`

Gruppe `detect`, Inhaltstyp `mpa/file`.

Eingänge: `in` · Ausgänge: `out`, `unmatched`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `reference` | select | "register" | ja |
| `source_field` | string | "mpa_no" | ja |
| `match` | select | "longest_prefix" | ja |
| `normalize` | select | "digits" | ja |
| `min_length` | int | 4 | ja |
| `mapping` | mapping | [{"from": "order_no", "to": "order_no"}, {"from": "project"… | ja |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `attr.regex`

Gruppe `detect`, Inhaltstyp `mpa/file`.

Eingänge: `in` · Ausgänge: `out`, `unmatched`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `source` | select | "filename" | ja |
| `patterns` | patterns | [] | ja |
| `cleanup` | cleanup | [] | ja |
| `stop_after_match` | bool | false | ja |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `docgraph.assemble`

Gruppe `detect`, Inhaltstyp `mpa/file`, erzeugt `mpa/evidence`.

Eingänge: `in` · Ausgänge: `out`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `max_unit_chars` | int | 2000 | ja |
| `min_unit_chars` | int | 80 | ja |
| `table_rows` | bool | true | ja |
| `max_rows_per_table` | int | 40 | ja |
| `section_units` | bool | true | ja |
| `section_excerpt_chars` | int | 700 | ja |
| `max_context_chars` | int | 600 | ja |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `docgraph.link`

Gruppe `model`, Inhaltstyp `*part`.

Eingänge: `in` · Ausgänge: `out`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `model` | vision_model | "qwen3.8-unsloth:27b-q8_0" | ja |
| `prompt` | prompt | "Du analysierst den semantischen Aufbau einer Seite eines D… | ja |
| `excerpt_chars` | int | 240 | ja |
| `num_ctx` | int | 16384 | ja |
| `max_tokens` | int | 2500 | ja |
| `temperature` | float | 0.2 | ja |
| `top_p` | float | 0.9 | ja |
| `top_k` | int | 20 | ja |
| `min_p` | float | 0.05 | ja |
| `repeat_penalty` | float | 1.0 | ja |
| `repeat_last_n` | int | 0 | ja |
| `presence_penalty` | float | 0.0 | ja |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `embed.evidence`

Gruppe `embed`, Inhaltstyp `mpa/file`.

Eingänge: `in` · Ausgänge: `out`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `model` | embed_model | "nemotron-3-embed:8b" | ja |
| `num_ctx` | int | 8192 | ja |
| `max_chars` | int | 3000 | ja |
| `include_context` | bool | true | ja |
| `batch` | int | 16 | nein |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `embed.visual`

Gruppe `embed`, Inhaltstyp `*visual`.

Eingänge: `in` · Ausgänge: `out`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `model` | embed_model | "qwen3-vl-embedding-8b" | ja |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `image:extract`

Gruppe `ingest`, Inhaltstyp `mpa/file`, erzeugt `image/picture`.

Eingänge: `in` · Ausgänge: `out`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `max_megapixels` | float | 400.0 | ja |

### `llm.extract`

Gruppe `model`, Inhaltstyp `mpa/file`.

Eingänge: `in`, `text` · Ausgänge: `out`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `model` | model | "qwen3.8-unsloth:27b-q8_0" | ja |
| `prompt` | prompt | "Du extrahierst Metadaten aus einem Dokument.{holdings} Unt… | ja |
| `max_page_chars` | int | 4000 | ja |
| `max_total_chars` | int | 14000 | ja |
| `fulltext_page_limit` | int | 8 | ja |
| `ask` | ask | [] | ja |
| `show_aliases` | bool | false | ja |
| `num_ctx` | int | 16384 | ja |
| `max_tokens` | int | 2000 | ja |
| `temperature` | float | 0.2 | ja |
| `top_p` | float | 0.9 | ja |
| `top_k` | int | 20 | ja |
| `min_p` | float | 0.05 | ja |
| `repeat_penalty` | float | 1.0 | ja |
| `repeat_last_n` | int | 0 | ja |
| `presence_penalty` | float | 0.0 | ja |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `pdf:blocks`

Gruppe `ingest`, Inhaltstyp `mpa/page`, erzeugt `pdf/block`.

Eingänge: `in` · Ausgänge: `out`, `empty`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `heading_scale` | float | 1.15 | ja |
| `tables` | bool | true | ja |
| `max_blocks` | int | 200 | ja |

### `pdf:blocks_ocr`

Gruppe `ingest`, Inhaltstyp `mpa/page`, erzeugt `pdf/block`.

Eingänge: `in` · Ausgänge: `out`, `weak`, `empty`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `lang` | string | "deu" | ja |
| `dpi` | int | 200 | ja |
| `heading_scale` | float | 1.15 | ja |
| `max_blocks` | int | 200 | ja |
| `weak_on_tables` | bool | true | ja |
| `min_word_share` | float | 0.6 | ja |

### `pdf:blocks_vlm`

Gruppe `model`, Inhaltstyp `mpa/page`, erzeugt `pdf/block`.

Eingänge: `in` · Ausgänge: `out`, `empty`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `model` | vision_model | "paddleocr-vl" | ja |
| `engine` | select | "full" | ja |
| `lang` | string | "deu" | ja |
| `dpi` | int | 200 | ja |
| `prompt_text` | prompt | "OCR:" | ja |
| `prompt_table` | prompt | "Table Recognition:" | ja |
| `prompt_formula` | prompt | "Formula Recognition:" | ja |
| `heading_scale` | float | 1.15 | ja |
| `max_blocks` | int | 200 | ja |
| `num_ctx` | int | 12288 | ja |
| `max_tokens` | int | 1200 | ja |

### `pdf:extract`

Gruppe `ingest`, Inhaltstyp `mpa/file`, erzeugt `mpa/page`.

Eingänge: `in` · Ausgänge: `out`, `empty`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `skip_empty` | bool | true | ja |

### `pdf:figures`

Gruppe `detect`, Inhaltstyp `mpa/page`, erzeugt `pdf/figure`.

Eingänge: `in` · Ausgänge: `out`, `empty`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `min_area_frac` | float | 0.03 | ja |
| `max_area_frac` | float | 0.85 | ja |
| `min_points` | int | 24 | ja |
| `min_pixels` | int | 64 | ja |
| `tables` | bool | true | ja |
| `min_table_cells` | int | 4 | ja |
| `max_items` | int | 12 | ja |
| `dpi` | int | 150 | ja |

### `pdf:gate`

Gruppe `detect`, Inhaltstyp `mpa/page`.

Eingänge: `in` · Ausgänge: `has_graphics`, `text_only`, `error`

### `pdf:layout_route`

Gruppe `flow`, Inhaltstyp `mpa/page`.

Eingänge: `in` · Ausgänge: `native`, `vlm`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `min_chars` | int | 32 | ja |
| `max_garbled` | float | 0.15 | ja |

### `pdf:route`

Gruppe `flow`, Inhaltstyp `mpa/file`.

Eingänge: `in` · Ausgänge: `text`, `scan`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `min_avg_chars` | int | 50 | ja |

### `pdf:searchable`

Gruppe `ingest`, Inhaltstyp `mpa/file`.

Eingänge: `in` · Ausgänge: `out`, `skipped`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `lang` | string | "deu" | ja |
| `dpi` | int | 200 | ja |
| `min_avg_chars` | int | 50 | ja |

### `route.file`

Gruppe `flow`, Inhaltstyp `mpa/file`.

Eingänge: `in` · Ausgänge: `other`, Ausgänge zusätzlich aus `rules`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `rules` | file_routes | [] | ja |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `source.documents`

Gruppe `ingest`, Inhaltstyp `mpa/file`, nur einmal je Pipeline.

Eingänge: — · Ausgänge: `out`

### `store.attributes`

Gruppe `projection`, Inhaltstyp `mpa/file`, nur einmal je Pipeline.

Eingänge: `in` · Ausgänge: `out`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `fields` | fields | [] | ja |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `store.item`

Gruppe `projection`, Inhaltstyp `*item`, nur einmal je Pipeline.

Eingänge: `text` · Ausgänge: `out`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `embed` | bool | true | ja |
| `model` | embed_model | "qwen3-embedding:4b" | ja |
| `num_ctx` | int | 8192 | ja |
| `min_chars` | int | 1 | ja |
| `max_chars` | int | 6000 | ja |
| `batch` | int | 16 | nein |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `text.compose`

Gruppe `ingest`, Inhaltstyp `*part`.

Eingänge: `text` · Ausgänge: `out`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `vision.analyze`

Gruppe `model`, Inhaltstyp `*part`, erzeugt `mpa/analysis`.

Eingänge: `in`, `text` · Ausgänge: `out`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `model` | vision_model | "qwen3.8-27b-fp8" | ja |
| `prompt` | prompt | "Du siehst EINE Seite eines Dokuments als Bild.{holdings} U… | ja |
| `context_chars` | int | 6000 | ja |
| `dpi` | int | 150 | ja |
| `dpi_scan` | int | 200 | ja |
| `scan_chars` | int | 50 | ja |
| `num_ctx` | int | 32768 | ja |
| `max_tokens` | int | 1500 | ja |
| `temperature` | float | 0.6 | ja |
| `top_p` | float | 0.95 | ja |
| `top_k` | int | 20 | ja |
| `min_p` | float | 0.0 | ja |
| `repeat_penalty` | float | 1.1 | ja |
| `repeat_last_n` | int | 64 | ja |
| `presence_penalty` | float | 1.0 | ja |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `vision.describe`

Gruppe `model`, Inhaltstyp `*described`.

Eingänge: `in`, `text` · Ausgänge: `out`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `model` | vision_model | "qwen3.6:35b-a3b" | ja |
| `prompt` | prompt | "Du siehst eine einzelne {kind_label} aus einem Dokument.{h… | ja |
| `context_chars` | int | 2400 | ja |
| `num_ctx` | int | 12288 | ja |
| `max_tokens` | int | 600 | ja |
| `temperature` | float | 0.6 | ja |
| `top_p` | float | 0.95 | ja |
| `top_k` | int | 20 | ja |
| `min_p` | float | 0.0 | ja |
| `repeat_penalty` | float | 1.1 | ja |
| `repeat_last_n` | int | 64 | ja |
| `presence_penalty` | float | 1.0 | ja |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

### `vision.structure`

Gruppe `model`, Inhaltstyp `*described`.

Eingänge: `in`, `text` · Ausgänge: `out`, `error`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `model` | vision_model | "paddleocr-vl" | ja |
| `prompt_table` | prompt | "Table Recognition:" | ja |
| `prompt_figure` | prompt | "OCR:" | ja |
| `num_ctx` | int | 12288 | ja |
| `max_tokens` | int | 800 | ja |
| `temperature` | float | 0.6 | ja |
| `top_p` | float | 0.95 | ja |
| `top_k` | int | 20 | ja |
| `min_p` | float | 0.0 | ja |
| `repeat_penalty` | float | 1.1 | ja |
| `repeat_last_n` | int | 64 | ja |
| `presence_penalty` | float | 1.0 | ja |
| `batch_size` | int | 64 | nein |
| `min_batch` | int | 1 | nein |
| `priority` | float | 1.0 | nein |
| `max_attempts` | int | 3 | nein |

## Graph (maschinenlesbar)

```json
{
  "format": "mpa.pipeline/1",
  "name": "Tiefes multimodales RAG",
  "description": "Jede Seite, jedes Diagramm, jede Tabelle und jedes Foto mit dem stärksten Dokument-Sehmodell auf einer A100 in der Tiefe gelesen: die Tiefenlesung als eigenes Item neben dem verbindlichen Seitentext, Belegstellen, Bildvektoren für Seiten und Abbildungen, Cross-Encoder und multimodaler Reranker hinter der Fusion",
  "retrieval": "hybrid",
  "retrieval_params": {
    "rerank_candidates": 30,
    "reranker_model": "qwen3-reranker-8b",
    "vl_reranker_model": "qwen3-vl-reranker-8b"
  },
  "nodes": [
    {
      "node_id": "analyze_page",
      "kind": "vision.analyze",
      "label": "Seite tief lesen (tiefes VLM)",
      "params": {
        "model": "qwen3.8-27b-fp8",
        "max_tokens": 1500
      },
      "pos_x": 1480.0,
      "pos_y": 560.0,
      "aspects": [
        "full"
      ],
      "step_key": "2d2bf9d96097f705"
    },
    {
      "node_id": "assemble",
      "kind": "docgraph.assemble",
      "label": "Belegstellen",
      "params": {},
      "pos_x": 1720.0,
      "pos_y": 380.0,
      "aspects": null,
      "step_key": "e2961e918ec412cb"
    },
    {
      "node_id": "attributes",
      "kind": "store.attributes",
      "label": "Merkmale übernehmen",
      "params": {
        "fields": [
          {
            "id": "customer",
            "type": "string",
            "name_de": "Kunde",
            "name_en": "Customer",
            "aliases": "auftraggeber",
            "facet": true,
            "display": "line"
          },
          {
            "id": "test_date",
            "type": "date",
            "name_de": "Prüfdatum",
            "name_en": "Test date"
          },
          {
            "id": "year",
            "type": "int",
            "name_de": "Jahr",
            "name_en": "Year",
            "aliases": "jahre",
            "facet": true,
            "display": "line"
          },
          {
            "id": "test_object",
            "type": "string",
            "name_de": "Prüfgegenstand",
            "name_en": "Test object",
            "display": "summary"
          },
          {
            "id": "summary",
            "type": "text",
            "name_de": "Zusammenfassung",
            "name_en": "Summary",
            "display": "summary"
          },
          {
            "id": "material",
            "type": "multi",
            "name_de": "Werkstoff",
            "name_en": "Material",
            "aliases": "werkstoff,werkstoffe"
          },
          {
            "id": "material_group",
            "type": "multi",
            "name_de": "Werkstoffgruppe",
            "name_en": "Material group",
            "aliases": "wsgruppe,materialgroup",
            "vocabulary": "Werkstoffgruppe",
            "facet": true
          },
          {
            "id": "process",
            "type": "multi",
            "name_de": "Verfahren",
            "name_en": "Process",
            "aliases": "prozess",
            "facet": true,
            "vocabulary": "VerfahrenHauptgruppe:+WPS,FSW,USS,LSS,RBS,ESS,LBSS,DFS,DSF,KPS,LOT,KLE,MIG,MAG,WIG,UP,SPR,FUG,BS,RS,PS,TOR,CHL|VerfahrenUntergruppe:+FSW,BS,RS,PS,TOR"
          },
          {
            "id": "topic",
            "type": "multi",
            "name_de": "Thema",
            "name_en": "Topic",
            "aliases": "themen",
            "vocabulary": "VerfahrenHauptgruppe:-WPS,FSW,USS,LSS,RBS,ESS,LBSS,DFS,DSF,KPS,LOT,KLE,MIG,MAG,WIG,UP,SPR,FUG,BS,RS,PS,TOR,CHL"
          },
          {
            "id": "standard",
            "type": "multi",
            "name_de": "Norm",
            "name_en": "Standard",
            "aliases": "normen,standards",
            "facet": true
          }
        ]
      },
      "pos_x": 2220.0,
      "pos_y": 40.0,
      "aspects": [
        "full",
        "minimal",
        "standard"
      ],
      "step_key": "0f46929c51d37899"
    },
    {
      "node_id": "blocks_native",
      "kind": "pdf:blocks",
      "label": "Blöcke aus der Textebene",
      "params": {},
      "pos_x": 960.0,
      "pos_y": 200.0,
      "aspects": null,
      "step_key": "47ab6013d3995c9e"
    },
    {
      "node_id": "blocks_ocr",
      "kind": "pdf:blocks_ocr",
      "label": "Blöcke per Tesseract (Scan-Seiten)",
      "params": {},
      "pos_x": 960.0,
      "pos_y": 380.0,
      "aspects": [
        "full",
        "minimal",
        "standard"
      ],
      "step_key": "bf01c56e0f224820"
    },
    {
      "node_id": "blocks_vlm",
      "kind": "pdf:blocks_vlm",
      "label": "Blöcke per PaddleOCR-VL (schwache Scan-Seiten)",
      "params": {
        "model": "paddleocr-vl"
      },
      "pos_x": 1220.0,
      "pos_y": 500.0,
      "aspects": [
        "full",
        "standard"
      ],
      "step_key": "ca47f70bacdbe958"
    },
    {
      "node_id": "compose_page",
      "kind": "text.compose",
      "label": "Textfassung der Seite",
      "params": {},
      "pos_x": 1220.0,
      "pos_y": 300.0,
      "aspects": null,
      "step_key": "8b1bda8b208651f8"
    },
    {
      "node_id": "derive",
      "kind": "attr.derive",
      "label": null,
      "params": {
        "derivations": [
          {
            "to": "year",
            "op": "year",
            "from": "test_date"
          }
        ]
      },
      "pos_x": 1980.0,
      "pos_y": 40.0,
      "aspects": null,
      "step_key": "9cb69bfcf8cb0513"
    },
    {
      "node_id": "describe_figure",
      "kind": "vision.describe",
      "label": "Abbildung tief lesen (tiefes VLM)",
      "params": {
        "model": "qwen3.8-27b-fp8",
        "prompt": "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} Analysiere sie vollständig und sachlich als Markdown mit diesen Punkten:\n- **Art**: Diagrammtyp (Linien-, Balken-, Streudiagramm, Messkurve, Zeitverlauf, Kennlinie …), Foto (Übersicht, Detail, Bruchfläche, Prüfaufbau), Skizze oder Tabelle.\n- **Gegenstand**: Bauteil, Probe, Material, Prüfung, Verfahren — nur, wenn beschriftet oder im Kontext belegt.\n- **Achsen und Legende** (bei Diagrammen): Größe, Einheit und Wertebereich je Achse; Kurven und Serien mit ihrem Legendentext.\n- **Abgelesene Werte**: an beschrifteten oder markierten Punkten, jeder Wert mit Einheit; der Verlauf in einem Satz; danach die Zeile „Ablesegenauigkeit: …“.\n- **Tabellenwerte**: bei einer Tabelle die Zellen exakt wie gedruckt als Markdown-Tabelle — steht der Zellentext in den Strukturdaten, übernimm ihn von dort und lies ihn nicht neu ab.\n- **Befunde** (bei Fotos): Risse, Schäden, Verformungen, Verfärbungen, Bruchmerkmale, mit ihrer Lage; Maßstab oder Vergrößerung, wenn angegeben.\n- **Unsicher**: Unleserliches oder Mehrdeutiges — nie raten, stattdessen „nicht lesbar“.\nNenne die Bild- oder Tabellennummer, wenn sie im Kontext steht. Erfinde keine Werte, Nummern, Bezeichnungen oder Normen. Gib NUR die Analyse zurück, keine Einleitung.{context}{structure}",
        "max_tokens": 800
      },
      "pos_x": 1480.0,
      "pos_y": 940.0,
      "aspects": [
        "full"
      ],
      "step_key": "7c8706e02492bf93"
    },
    {
      "node_id": "describe_picture",
      "kind": "vision.describe",
      "label": "Bild tief lesen (tiefes VLM)",
      "params": {
        "model": "qwen3.8-27b-fp8",
        "prompt": "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} Analysiere sie vollständig und sachlich als Markdown mit diesen Punkten:\n- **Art**: Diagrammtyp (Linien-, Balken-, Streudiagramm, Messkurve, Zeitverlauf, Kennlinie …), Foto (Übersicht, Detail, Bruchfläche, Prüfaufbau), Skizze oder Tabelle.\n- **Gegenstand**: Bauteil, Probe, Material, Prüfung, Verfahren — nur, wenn beschriftet oder im Kontext belegt.\n- **Achsen und Legende** (bei Diagrammen): Größe, Einheit und Wertebereich je Achse; Kurven und Serien mit ihrem Legendentext.\n- **Abgelesene Werte**: an beschrifteten oder markierten Punkten, jeder Wert mit Einheit; der Verlauf in einem Satz; danach die Zeile „Ablesegenauigkeit: …“.\n- **Tabellenwerte**: bei einer Tabelle die Zellen exakt wie gedruckt als Markdown-Tabelle — steht der Zellentext in den Strukturdaten, übernimm ihn von dort und lies ihn nicht neu ab.\n- **Befunde** (bei Fotos): Risse, Schäden, Verformungen, Verfärbungen, Bruchmerkmale, mit ihrer Lage; Maßstab oder Vergrößerung, wenn angegeben.\n- **Unsicher**: Unleserliches oder Mehrdeutiges — nie raten, stattdessen „nicht lesbar“.\nNenne die Bild- oder Tabellennummer, wenn sie im Kontext steht. Erfinde keine Werte, Nummern, Bezeichnungen oder Normen. Gib NUR die Analyse zurück, keine Einleitung.{context}{structure}",
        "max_tokens": 800
      },
      "pos_x": 700.0,
      "pos_y": 1320.0,
      "aspects": [
        "full"
      ],
      "step_key": "204093579c11fea2"
    },
    {
      "node_id": "detect_figure",
      "kind": "pdf:figures",
      "label": "Abbildungen und Tabellen",
      "params": {},
      "pos_x": 960.0,
      "pos_y": 940.0,
      "aspects": null,
      "step_key": "16b37853cbddfa28"
    },
    {
      "node_id": "divide_page",
      "kind": "pdf:extract",
      "label": "Seiten",
      "params": {},
      "pos_x": 440.0,
      "pos_y": 420.0,
      "aspects": null,
      "step_key": "4ebf4203991e8cc2"
    },
    {
      "node_id": "divide_picture",
      "kind": "image:extract",
      "label": "Bild als Ganzes",
      "params": {},
      "pos_x": 440.0,
      "pos_y": 1320.0,
      "aspects": null,
      "step_key": "fd8fee60179e1050"
    },
    {
      "node_id": "embed_evidence",
      "kind": "embed.evidence",
      "label": "Belegstellen einbetten",
      "params": {
        "model": "qwen3-embedding:8b-fp16"
      },
      "pos_x": 1980.0,
      "pos_y": 380.0,
      "aspects": [
        "full"
      ],
      "step_key": "15a3ddc760fbed23"
    },
    {
      "node_id": "embed_figure_visual",
      "kind": "embed.visual",
      "label": "Abbildungen als Bild einbetten",
      "params": {
        "model": "qwen3-vl-embedding-8b"
      },
      "pos_x": 1220.0,
      "pos_y": 1120.0,
      "aspects": [
        "full"
      ],
      "step_key": "64c70f062c5686cb"
    },
    {
      "node_id": "embed_page_visual",
      "kind": "embed.visual",
      "label": "Seitenbilder einbetten",
      "params": {
        "model": "qwen3-vl-embedding-8b"
      },
      "pos_x": 700.0,
      "pos_y": 780.0,
      "aspects": [
        "full"
      ],
      "step_key": "129f64b4b7fa9343"
    },
    {
      "node_id": "embed_picture_visual",
      "kind": "embed.visual",
      "label": "Bilder als Bild einbetten",
      "params": {
        "model": "qwen3-vl-embedding-8b"
      },
      "pos_x": 700.0,
      "pos_y": 1500.0,
      "aspects": [
        "full"
      ],
      "step_key": "4ac8eae49cb4e0ad"
    },
    {
      "node_id": "gate_page",
      "kind": "pdf:gate",
      "label": "Hat die Seite Grafik?",
      "params": {},
      "pos_x": 700.0,
      "pos_y": 940.0,
      "aspects": null,
      "step_key": "99dd397928f1c98b"
    },
    {
      "node_id": "kind",
      "kind": "route.file",
      "label": "Dateiart",
      "params": {
        "rules": [
          {
            "id": "pdf",
            "field": "plugin",
            "op": "==",
            "value": "pdf"
          },
          {
            "id": "image",
            "field": "plugin",
            "op": "==",
            "value": "image"
          }
        ]
      },
      "pos_x": 200.0,
      "pos_y": 420.0,
      "aspects": null,
      "step_key": "a5085d5fb7659749"
    },
    {
      "node_id": "link_page",
      "kind": "docgraph.link",
      "label": "Blöcke semantisch verknüpfen (tiefes VLM)",
      "params": {
        "model": "qwen3.8-27b-fp8"
      },
      "pos_x": 1480.0,
      "pos_y": 380.0,
      "aspects": [
        "full"
      ],
      "step_key": "e332748e29e08341"
    },
    {
      "node_id": "meta_page",
      "kind": "llm.extract",
      "label": "Metadaten",
      "params": {
        "model": "qwen3.8-27b-int4",
        "ask": [
          {
            "field": "customer",
            "type": "string",
            "describe": "Auftraggeber/Kunde (Firma oder Institution) oder null. Bei Forschungsvorhaben der Fördergeber (z.B. 'AiF', 'DFG'), bei studentischen Arbeiten null."
          },
          {
            "field": "test_date",
            "type": "date",
            "describe": "Datum des Berichts bzw. der Prüfung als 'YYYY-MM-DD', 'YYYY-MM' oder 'YYYY', sonst null"
          },
          {
            "field": "test_object",
            "type": "string",
            "describe": "was geprüft/untersucht wurde, ein Satzfragment, max. 120 Zeichen"
          },
          {
            "field": "summary",
            "type": "text",
            "describe": "2 bis 3 Sätze: Gegenstand, Vorgehen, zentrales Ergebnis"
          },
          {
            "field": "material",
            "type": "multi",
            "describe": "konkrete Werkstoffe/Legierungen wie im Text benannt, z.B. 'S355J2', 'AlMgSi0,5', 'X5CrNi18-10', 'CuCrZr' — nur die untersuchten"
          },
          {
            "field": "material_group",
            "type": "multi",
            "vocabulary": "Werkstoffgruppe"
          },
          {
            "field": "process",
            "type": "multi",
            "vocabulary": "VerfahrenHauptgruppe:+WPS,FSW,USS,LSS,RBS,ESS,LBSS,DFS,DSF,KPS,LOT,KLE,MIG,MAG,WIG,UP,SPR,FUG,BS,RS,PS,TOR,CHL|VerfahrenUntergruppe:+FSW,BS,RS,PS,TOR"
          },
          {
            "field": "topic",
            "type": "multi",
            "vocabulary": "VerfahrenHauptgruppe:-WPS,FSW,USS,LSS,RBS,ESS,LBSS,DFS,DSF,KPS,LOT,KLE,MIG,MAG,WIG,UP,SPR,FUG,BS,RS,PS,TOR,CHL"
          },
          {
            "field": "standard",
            "type": "multi",
            "describe": "zitierte Normen/Regelwerke, z.B. 'DIN EN ISO 6892-1', 'DIN EN 1992-1-1'"
          }
        ]
      },
      "pos_x": 1720.0,
      "pos_y": 40.0,
      "aspects": null,
      "step_key": "d696c51380107c49"
    },
    {
      "node_id": "name",
      "kind": "attr.regex",
      "label": null,
      "params": {},
      "pos_x": 200.0,
      "pos_y": 40.0,
      "aspects": null,
      "step_key": "bc3e0d42b84526cf"
    },
    {
      "node_id": "ocr_pdf",
      "kind": "pdf:searchable",
      "label": "Durchsuchbare Fassung (OCR)",
      "params": {},
      "pos_x": 700.0,
      "pos_y": 620.0,
      "aspects": [
        "full",
        "minimal",
        "standard"
      ],
      "step_key": "1e0b6e7d78c735ee"
    },
    {
      "node_id": "pages_page",
      "kind": "pdf:layout_route",
      "label": "Textebene brauchbar?",
      "params": {},
      "pos_x": 700.0,
      "pos_y": 300.0,
      "aspects": null,
      "step_key": "9f155f65229268de"
    },
    {
      "node_id": "project_analysis",
      "kind": "store.item",
      "label": "Tiefenlesungen veröffentlichen",
      "params": {
        "model": "qwen3-embedding:8b-fp16"
      },
      "pos_x": 1740.0,
      "pos_y": 560.0,
      "aspects": {
        "text": [
          "full"
        ],
        "vector": [
          "full"
        ]
      },
      "step_key": "f5ca1e623030f6a6"
    },
    {
      "node_id": "project_figure",
      "kind": "store.item",
      "label": "Abbildungen veröffentlichen",
      "params": {
        "model": "qwen3-embedding:8b-fp16"
      },
      "pos_x": 1740.0,
      "pos_y": 940.0,
      "aspects": {
        "text": [
          "full"
        ],
        "vector": [
          "full"
        ]
      },
      "step_key": "a6194aeb5588f787"
    },
    {
      "node_id": "project_page",
      "kind": "store.item",
      "label": "Seiten veröffentlichen",
      "params": {
        "model": "qwen3-embedding:8b-fp16"
      },
      "pos_x": 1480.0,
      "pos_y": 200.0,
      "aspects": {
        "text": [
          "full",
          "minimal",
          "standard"
        ],
        "vector": [
          "full",
          "standard"
        ]
      },
      "step_key": "83721cd97dc48a2c"
    },
    {
      "node_id": "project_picture",
      "kind": "store.item",
      "label": "Bilder veröffentlichen",
      "params": {
        "model": "qwen3-embedding:8b-fp16"
      },
      "pos_x": 960.0,
      "pos_y": 1320.0,
      "aspects": {
        "text": [
          "full"
        ],
        "vector": [
          "full"
        ]
      },
      "step_key": "39ea17a7aa3771ba"
    },
    {
      "node_id": "register",
      "kind": "attr.lookup",
      "label": null,
      "params": {},
      "pos_x": 440.0,
      "pos_y": 40.0,
      "aspects": null,
      "step_key": "622a08a6d9d9aaf6"
    },
    {
      "node_id": "route_pdf",
      "kind": "pdf:route",
      "label": "Textebene oder Scan?",
      "params": {},
      "pos_x": 440.0,
      "pos_y": 620.0,
      "aspects": null,
      "step_key": "90881ce092eb8a7d"
    },
    {
      "node_id": "source",
      "kind": "source.documents",
      "label": null,
      "params": {},
      "pos_x": 0.0,
      "pos_y": 420.0,
      "aspects": null,
      "step_key": "c06499e6bc68c002"
    },
    {
      "node_id": "structure_figure",
      "kind": "vision.structure",
      "label": "Strukturextraktion (PaddleOCR-VL)",
      "params": {
        "model": "paddleocr-vl"
      },
      "pos_x": 1220.0,
      "pos_y": 940.0,
      "aspects": [
        "full"
      ],
      "step_key": "be3a08825e030797"
    }
  ],
  "edges": [
    {
      "from_node": "analyze_page",
      "from_port": "out",
      "to_node": "project_analysis",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "assemble",
      "from_port": "out",
      "to_node": "embed_evidence",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "blocks_native",
      "from_port": "out",
      "to_node": "compose_page",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "blocks_ocr",
      "from_port": "empty",
      "to_node": "blocks_vlm",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "blocks_ocr",
      "from_port": "out",
      "to_node": "compose_page",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "blocks_ocr",
      "from_port": "weak",
      "to_node": "blocks_vlm",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "blocks_ocr",
      "from_port": "weak",
      "to_node": "compose_page",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "blocks_vlm",
      "from_port": "out",
      "to_node": "compose_page",
      "to_port": "text",
      "waypoints": [],
      "precedence": 1
    },
    {
      "from_node": "compose_page",
      "from_port": "out",
      "to_node": "analyze_page",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "compose_page",
      "from_port": "out",
      "to_node": "describe_figure",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "compose_page",
      "from_port": "out",
      "to_node": "link_page",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "compose_page",
      "from_port": "out",
      "to_node": "meta_page",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "compose_page",
      "from_port": "out",
      "to_node": "project_page",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "derive",
      "from_port": "out",
      "to_node": "attributes",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "describe_figure",
      "from_port": "out",
      "to_node": "project_figure",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "describe_picture",
      "from_port": "out",
      "to_node": "project_picture",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "detect_figure",
      "from_port": "out",
      "to_node": "embed_figure_visual",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "detect_figure",
      "from_port": "out",
      "to_node": "structure_figure",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "divide_page",
      "from_port": "empty",
      "to_node": "pages_page",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "divide_page",
      "from_port": "out",
      "to_node": "analyze_page",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "divide_page",
      "from_port": "out",
      "to_node": "embed_page_visual",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "divide_page",
      "from_port": "out",
      "to_node": "gate_page",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "divide_page",
      "from_port": "out",
      "to_node": "pages_page",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "divide_picture",
      "from_port": "out",
      "to_node": "describe_picture",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "divide_picture",
      "from_port": "out",
      "to_node": "embed_picture_visual",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "gate_page",
      "from_port": "has_graphics",
      "to_node": "detect_figure",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "kind",
      "from_port": "image",
      "to_node": "divide_picture",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "kind",
      "from_port": "pdf",
      "to_node": "divide_page",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "kind",
      "from_port": "pdf",
      "to_node": "meta_page",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "kind",
      "from_port": "pdf",
      "to_node": "route_pdf",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "link_page",
      "from_port": "out",
      "to_node": "assemble",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "meta_page",
      "from_port": "out",
      "to_node": "derive",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "name",
      "from_port": "out",
      "to_node": "attributes",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "name",
      "from_port": "out",
      "to_node": "register",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "pages_page",
      "from_port": "native",
      "to_node": "blocks_native",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "pages_page",
      "from_port": "vlm",
      "to_node": "blocks_ocr",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "register",
      "from_port": "out",
      "to_node": "attributes",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "route_pdf",
      "from_port": "scan",
      "to_node": "ocr_pdf",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "source",
      "from_port": "out",
      "to_node": "kind",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "source",
      "from_port": "out",
      "to_node": "name",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "structure_figure",
      "from_port": "out",
      "to_node": "describe_figure",
      "to_port": "in",
      "waypoints": []
    }
  ]
}
```
