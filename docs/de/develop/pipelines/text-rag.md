# Pipeline „Text-RAG"

Text-RAG nach Lehrbuch: Passagen mit Kontextzeile, hybride Suche (BM25 + Vektor, RRF-Fusion), Cross-Encoder-Reranking; Abbildungen nur mit kurzer Bildunterschrift eines kleinen Sehmodells

Export aus dem Index (Format `mpa.pipeline/1`). Suchmodus `hybrid`, 27 Knoten, 35 Kanten.

Diese Datei ist **generiert** — Quelle ist der Index, nicht umgekehrt. Neu erzeugen mit:

```bash
uv run python tools/export_pipeline.py --name "Text-RAG" -o <datei>
```

Benötigte Modelle am Orchestrator: `paddleocr-vl`, `qwen3-embedding:8b-fp16`, `qwen3-vl:8b`, `qwen3.8-27b-int4`.

## Das Verfahren

**Ansatz.** Text-RAG nach Lehrbuch — das Referenzverfahren der RAG-Literatur,
lokal und ordentlich gebaut: Dokumenttext in Passagen, Passagen als Vektoren,
hybride Suche, Cross-Encoder-Reranking, Antwort mit Belegen. Kein großes
Sehmodell, kein Dokumentgraph, keine Bildvektoren, keine Qualitätskaskade.
Abbildungen bekommen nur eine kurze Bildunterschrift von einem kleinen Modell,
damit ein Diagramm wenigstens über Wörter auffindbar ist. Es ist eines der
Verfahren, die der Verfahrensbericht nebeneinanderstellt; das aufwendige
Gegenstück ist das [tiefe multimodale RAG](deep-multimodal).

**Was vorgerechnet wird (je Bericht, einmal).**

1. *Text.* `pdf:extract` teilt den Bericht in Seiten und liest die Textebene.
   `pdf:layout_route` prüft je Seite, ob diese Textebene brauchbar ist (genug
   Zeichen, nicht beschädigt). Was sie nicht trägt — ein Scan, ein
   eingescannter Anhang, eine kaputte Kodierung — liest `pdf:blocks_ocr` mit
   Tesseract, ohne Modell und auf jeder Stufe: aus der durchsuchbaren Fassung
   der Datei, wo es sie gibt, sonst mit derselben Erkennung selbst. Was
   Tesseract nur schwach oder gar nicht lesen konnte (Ausgänge `weak` und
   `empty`), liest ab Stufe `standard` `pdf:blocks_vlm` mit PaddleOCR-VL noch
   einmal (vLLM `paddleocr-vl`, Engine `full`: Layouterkennung und Erkennung je
   Region in einem Aufruf). `text.compose` macht daraus EINE Lesung je Seite:
   die Textebene, wo sie trägt, sonst die OCR — und wo PaddleOCR-VL gelesen
   hat, gewinnt seine Lesung, weil ihre Kante den höheren Vorrang hat.
   **Warum zwei OCR-Schritte:** Tesseract kostet keine GPU und macht jeden
   Scan schon auf der untersten Stufe über seine Wörter auffindbar;
   PaddleOCR-VL liest auf Scans deutlich besser (Real5-OmniDocBench) und wird
   deshalb dort eingesetzt, wo Tesseract versagt. Die durchsuchbare Fassung
   (`pdf:searchable`, Tesseract, CPU, nur Scan-Dateien über `pdf:route`) dient
   außerdem dem Leser: die gelbe Markierung eines Treffers braucht eine
   Textebene unter den Pixeln, die PaddleOCR-VL nicht in die Datei schreibt.
2. *Seiten.* `store.item` veröffentlicht jede Seite mit ihrem Volltext —
   Stichwortindex und `read_page` —, **ohne Vektor** (`embed: false`).
3. *Passagen.* `text.chunk` schneidet die Seitenlesung ohne Modell in Passagen
   von 1.500 Zeichen mit 200 Zeichen Überlappung (Absatzgrenze vor Satzgrenze
   vor hartem Schnitt; ein Rest unter 200 Zeichen geht zur vorigen Passage).
   Jede Passage ist ein Element unter ihrer Seite (`mpa/passage`), wörtlich,
   nie umgeschrieben. Dazu eine deterministische Kontextzeile — „Bericht
   Beispielbericht_A, S. 7, Abschnitt: 3.2 Zugversuch" — als Beschriftung; das
   ist „Contextual Retrieval" ohne Modell. `store.item` veröffentlicht die
   Passage und bettet Kontextzeile und Text zusammen ein
   (`qwen3-embedding:8b-fp16`, 4.096 Dimensionen).
   **Passagen tragen die Vektoren, Seiten den Volltext und `read_page`** —
   kein Seitenvektor, also kein doppelter Vektor über demselben Text.
4. *Abbildungen.* `pdf:gate` → `pdf:figures` schneidet Abbildungen und
   Tabellen aus; `vision.describe` mit `qwen3-vl:8b` schreibt zwei Sätze
   Bildunterschrift (Art, Gegenstand, benannte Größen und Achsen — keine
   Deutung, keine erfundenen Zahlen, höchstens 150 Token); `store.item`
   veröffentlicht sie und bettet sie ein. Bilddateien (Image-Plugin) bekommen
   dieselbe Unterschrift.
5. *Merkmale.* `llm.extract` mit `qwen3.8-27b-int4` liest Kunde, Prüfdatum,
   Prüfgegenstand, Werkstoffe, Verfahren, Normen und Zusammenfassung aus den
   ersten und letzten Seiten (`_SEED_ASK`), `attr.regex`/`attr.lookup` den
   Dateinamen und das Auftragsregister, `attr.derive` das Jahr,
   `store.attributes` macht daraus Filter und `document_info`.

**Was zur Frage passiert.** Suchart `hybrid`: die Stichwortleiter (BM25 über
die Seiten) und ein dichter Arm je Vektorkanal — Passagen, deren Treffer an
ihrer Seite gemeldet werden (`_at_passage`), und Bildunterschriften — werden
per Reciprocal Rank Fusion auf die Seite zusammengeführt (dieselbe Seite aus
BM25 und aus drei Passagen ist EIN Fund). Die besten 30 gehen an den
Cross-Encoder `qwen3-reranker-8b` (vLLM `/v1/rerank`), der sie neu ordnet; die
besten acht bekommt der Agent, der mit `read_page`, `search_document`,
`find_figures` und `document_info` weiterarbeitet und mit Seitenbelegen
antwortet. Die Frage wird mit demselben Einbettungsmodell eingebettet wie die
Passagen (Instruct-Präfix der Qwen3-Embedding-Familie, `embed.format_for_model`).

**Analyse-Umfang (Stufen).** `minimal`: Seitentext (Textebene oder Tesseract),
die durchsuchbare Fassung der Scans, Merkmale — alles Suchbare, kein Vektor,
kein Sehmodell. `standard` und `full`: dazu PaddleOCR-VL für die schwach
gelesenen Scan-Seiten, Passagen mit Vektoren und Bildunterschriften mit
Vektoren. `full` kauft hier nichts über `standard` hinaus; die Stufe bleibt,
damit ein Vorhaben zwischen den Pipelines wechseln kann, ohne seinen Umfang
neu zu setzen.

**Was es kostet (Beispielkorpus: rund 10.000 Seiten, rund 12.000 erkannte
Abbildungen und Tabellen, einige Dutzend Scans; eine A100 80 GB je Dienst).**

| Schritt | Modell | Menge | Schätzung |
|---|---|---|---|
| Passagen einbetten | `qwen3-embedding:8b-fp16` (Ollama) | ~25.000 Passagen, ~8 Mio. Token inkl. Überlappung und Kontextzeile | ~1 h bei ~2.200 Token/s (gemessen an einem Einbettungsmodell gleicher Größenklasse) |
| Bildunterschriften | `qwen3-vl:8b` (Ollama) | ~12.000 Crops, je ~1.600 Bild-Token + 150 Antwort-Token | 6–12 h auf Ollama (1.000–2.000 Crops/h für ein 8-B-Modell; gemessen für 27–35 B: 600/h), 5–8 h auf vLLM (1.500–2.500/h) |
| Unterschriften einbetten | `qwen3-embedding:8b-fp16` | ~12.000 × ~60 Token | ~10 min |
| Scan-Seiten lesen | Tesseract (CPU), dann `paddleocr-vl` (vLLM) für die schwachen | ~1.500–2.500 Seiten (einige Dutzend Scans, geschätzt 40–65 Seiten je Bericht) | Tesseract: Stunden auf der CPU; PaddleOCR-VL: höchstens 1–3 h bei 2–5 s je Seite |
| Durchsuchbare Fassung | Tesseract (CPU) | einige Dutzend Dateien | Stunden auf der CPU, keine GPU |
| Merkmale | `qwen3.8-27b-int4` (vLLM, warm) | ein Aufruf je Bericht à ~5.000 Token Prompt | < 1 h |

Zusammen rund 10–20 GPU-Stunden, davon der Textteil allein unter zwei
Stunden — die Bildunterschriften sind der Posten. Kein Schritt sieht eine
ganze Seite als Bild; das ist der Unterschied zum
[tiefen multimodalen Verfahren](deep-multimodal).

**Benötigte Modelle.** `qwen3-embedding:8b-fp16` und `qwen3-vl:8b` als
Ollama-Tags oder über `MPA_OPENAI_COMPAT_MODELS` auf vLLM-Dienste abgebildet;
`qwen3.8-27b-int4`, `qwen3-reranker-8b` und `paddleocr-vl` auf vLLM über
`MPA_OPENAI_COMPAT_MODELS`. Alle Namen sind Parameter des Skripts (`--embed`,
`--reranker`, `--caption-model`, `--meta-model`, `--ocr-model`).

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
| 2 | `kind` | `route.file` | Dateiart | — | `rules` = [{"id": "image", "field": "content_type", "op": "==", "value": "image/svg+xml"}, {"id": "… |
| 3 | `name` | `attr.regex` | Aus dem Dateinamen lesen | — | — |
| 4 | `divide_drawing` | `image:drawing` | Bilder | — | — |
| 5 | `divide_page` | `pdf:extract` | Seiten | — | — |
| 6 | `divide_picture` | `image:extract` | Bilder | — | — |
| 7 | `route_pdf` | `pdf:route` | Textebene oder Scan? | — | — |
| 8 | `register` | `attr.lookup` | Im Auftragsregister nachschlagen | — | — |
| 9 | `caption_drawing` | `vision.describe` | Bildunterschrift (kleines Sehmodell) | standard, full | `max_tokens` = 150, `model` = "qwen3-vl:8b", `prompt` = "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} Schreibe eine kurze B… |
| 10 | `gate_figure` | `pdf:gate` | Grafik auf der Seite? | — | — |
| 11 | `pages_page` | `pdf:layout_route` | Textebene brauchbar? | — | — |
| 12 | `caption_picture` | `vision.describe` | Bildunterschrift (kleines Sehmodell) | standard, full | `max_tokens` = 150, `model` = "qwen3-vl:8b", `prompt` = "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} Schreibe eine kurze B… |
| 13 | `ocr_pdf` | `pdf:searchable` | Durchsuchbare Fassung (OCR) | minimal, standard, full | — |
| 14 | `project_drawing` | `store.item` | Bilder veröffentlichen | text: standard, full; vector: standard, full | `embed` = true, `model` = "qwen3-embedding:8b-fp16" |
| 15 | `detect_figure` | `pdf:figures` | Abbildungen ausschneiden | — | — |
| 16 | `ocr_text` | `pdf:blocks_ocr` | Scan-Seiten lesen (Tesseract) | minimal, standard, full | — |
| 17 | `project_picture` | `store.item` | Bilder veröffentlichen | text: standard, full; vector: standard, full | `embed` = true, `model` = "qwen3-embedding:8b-fp16" |
| 18 | `ocr_page` | `pdf:blocks_vlm` | Schwache Scan-Seiten lesen (PaddleOCR-VL) | standard, full | `engine` = "full", `model` = "paddleocr-vl" |
| 19 | `compose_page` | `text.compose` | Seitentext | — | — |
| 20 | `caption_figure` | `vision.describe` | Bildunterschrift (kleines Sehmodell) | standard, full | `max_tokens` = 150, `model` = "qwen3-vl:8b", `prompt` = "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} Schreibe eine kurze B… |
| 21 | `chunk_page` | `text.chunk` | Passagen schneiden | standard, full | — |
| 22 | `meta_page` | `llm.extract` | Metadaten extrahieren | — | `ask` = [{"field": "customer", "type": "string", "describe": "Auftraggeber/Kunde (Firma oder Inst…, `model` = "qwen3.8-27b-int4" |
| 23 | `project_page` | `store.item` | Seiten veröffentlichen | minimal, standard, full | `embed` = false, `model` = "qwen3-embedding:8b-fp16" |
| 24 | `project_figure` | `store.item` | Abbildungen veröffentlichen | text: standard, full; vector: standard, full | `embed` = true, `model` = "qwen3-embedding:8b-fp16" |
| 25 | `project_passage` | `store.item` | Passagen einbetten | text: standard, full; vector: standard, full | `embed` = true, `model` = "qwen3-embedding:8b-fp16" |
| 26 | `derive` | `attr.derive` | Jahr ableiten | — | `derivations` = [{"to": "year", "op": "year", "from": "test_date"}] |
| 27 | `attributes` | `store.attributes` | Merkmale übernehmen | minimal, standard, full | `fields` = [{"id": "customer", "type": "string", "name_de": "Kunde", "name_en": "Customer", "aliases… |

## Kanten

`Ausgang` ist der Port des Quellknotens; `Eingang` der Port des Zielknotens — `in` bringt die Elemente, `text` den Elementtext.

| Von | Ausgang | Nach | Eingang | Vorrang |
|---|---|---|---|---|
| `source` | `out` | `kind` | `in` | — |
| `source` | `out` | `name` | `in` | — |
| `kind` | `image` | `divide_drawing` | `in` | — |
| `kind` | `image` | `divide_picture` | `in` | — |
| `kind` | `pdf` | `divide_page` | `in` | — |
| `kind` | `pdf` | `meta_page` | `in` | — |
| `kind` | `pdf` | `route_pdf` | `in` | — |
| `name` | `out` | `attributes` | `in` | — |
| `name` | `out` | `register` | `in` | — |
| `divide_drawing` | `out` | `caption_drawing` | `in` | — |
| `divide_page` | `empty` | `pages_page` | `in` | — |
| `divide_page` | `out` | `gate_figure` | `in` | — |
| `divide_page` | `out` | `pages_page` | `in` | — |
| `divide_picture` | `out` | `caption_picture` | `in` | — |
| `route_pdf` | `scan` | `ocr_pdf` | `in` | — |
| `register` | `out` | `attributes` | `in` | — |
| `caption_drawing` | `out` | `project_drawing` | `text` | — |
| `gate_figure` | `has_graphics` | `detect_figure` | `in` | — |
| `pages_page` | `native` | `compose_page` | `text` | — |
| `pages_page` | `vlm` | `ocr_text` | `in` | — |
| `caption_picture` | `out` | `project_picture` | `text` | — |
| `detect_figure` | `out` | `caption_figure` | `in` | — |
| `ocr_text` | `empty` | `ocr_page` | `in` | — |
| `ocr_text` | `out` | `compose_page` | `text` | — |
| `ocr_text` | `weak` | `compose_page` | `text` | — |
| `ocr_text` | `weak` | `ocr_page` | `in` | — |
| `ocr_page` | `out` | `compose_page` | `text` | 1 |
| `compose_page` | `out` | `caption_figure` | `text` | — |
| `compose_page` | `out` | `chunk_page` | `text` | — |
| `compose_page` | `out` | `meta_page` | `text` | — |
| `compose_page` | `out` | `project_page` | `text` | — |
| `caption_figure` | `out` | `project_figure` | `text` | — |
| `chunk_page` | `out` | `project_passage` | `text` | — |
| `meta_page` | `out` | `derive` | `in` | — |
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

### `image:drawing`

Gruppe `ingest`, Inhaltstyp `mpa/file`, erzeugt `image/drawing`.

Eingänge: `in` · Ausgänge: `out`, `error`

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

### `text.chunk`

Gruppe `detect`, Inhaltstyp `*part`, erzeugt `mpa/passage`.

Eingänge: `text` · Ausgänge: `out`, `empty`

| Parameter | Typ | Vorgabe | Fingerabdruck |
|---|---|---|---|
| `target_chars` | int | 1500 | ja |
| `overlap_chars` | int | 200 | ja |
| `min_chars` | int | 200 | ja |
| `context` | bool | true | ja |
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

## Graph (maschinenlesbar)

```json
{
  "format": "mpa.pipeline/1",
  "name": "Text-RAG",
  "description": "Text-RAG nach Lehrbuch: Passagen mit Kontextzeile, hybride Suche (BM25 + Vektor, RRF-Fusion), Cross-Encoder-Reranking; Abbildungen nur mit kurzer Bildunterschrift eines kleinen Sehmodells",
  "retrieval": "hybrid",
  "retrieval_params": {
    "reranker_model": "qwen3-reranker-8b",
    "rerank_candidates": 30
  },
  "nodes": [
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
      "pos_x": 1800.0,
      "pos_y": 40.0,
      "aspects": [
        "full",
        "minimal",
        "standard"
      ],
      "step_key": "c2d41639e292f7e3"
    },
    {
      "node_id": "caption_drawing",
      "kind": "vision.describe",
      "label": "Bildunterschrift (kleines Sehmodell)",
      "params": {
        "model": "qwen3-vl:8b",
        "prompt": "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} Schreibe eine kurze Bildunterschrift in genau zwei Sätzen, damit die {kind_label} über Wörter auffindbar wird:\n1. Satz: die Art (Diagramm, Foto, Zeichnung, Skizze, Datentabelle) und was dargestellt ist — Probe, Material, Prüfung, Bauteil —, soweit aus dem Bild oder dem Kontext erkennbar.\n2. Satz: die benannten Größen, wie sie im Bild stehen — Achsenbeschriftungen mit Einheiten, Legendeneinträge, Tabellenspalten, Bezeichnungen.\nKeine Deutung, keine Bewertung, keine Zahlenwerte, die du nicht sicher lesen kannst; erfinde nichts. Was nicht lesbar ist, lässt du weg. Nenne die Bild- oder Tabellennummer, wenn sie im Kontext steht. Gib NUR die zwei Sätze zurück, keine Einleitung.{context}",
        "max_tokens": 150
      },
      "pos_x": 680.0,
      "pos_y": 900.0,
      "aspects": [
        "full",
        "standard"
      ],
      "step_key": "234840f74754882c"
    },
    {
      "node_id": "caption_figure",
      "kind": "vision.describe",
      "label": "Bildunterschrift (kleines Sehmodell)",
      "params": {
        "model": "qwen3-vl:8b",
        "prompt": "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} Schreibe eine kurze Bildunterschrift in genau zwei Sätzen, damit die {kind_label} über Wörter auffindbar wird:\n1. Satz: die Art (Diagramm, Foto, Zeichnung, Skizze, Datentabelle) und was dargestellt ist — Probe, Material, Prüfung, Bauteil —, soweit aus dem Bild oder dem Kontext erkennbar.\n2. Satz: die benannten Größen, wie sie im Bild stehen — Achsenbeschriftungen mit Einheiten, Legendeneinträge, Tabellenspalten, Bezeichnungen.\nKeine Deutung, keine Bewertung, keine Zahlenwerte, die du nicht sicher lesen kannst; erfinde nichts. Was nicht lesbar ist, lässt du weg. Nenne die Bild- oder Tabellennummer, wenn sie im Kontext steht. Gib NUR die zwei Sätze zurück, keine Einleitung.{context}",
        "max_tokens": 150
      },
      "pos_x": 1160.0,
      "pos_y": 700.0,
      "aspects": [
        "full",
        "standard"
      ],
      "step_key": "dffc369dca57b24f"
    },
    {
      "node_id": "caption_picture",
      "kind": "vision.describe",
      "label": "Bildunterschrift (kleines Sehmodell)",
      "params": {
        "model": "qwen3-vl:8b",
        "prompt": "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} Schreibe eine kurze Bildunterschrift in genau zwei Sätzen, damit die {kind_label} über Wörter auffindbar wird:\n1. Satz: die Art (Diagramm, Foto, Zeichnung, Skizze, Datentabelle) und was dargestellt ist — Probe, Material, Prüfung, Bauteil —, soweit aus dem Bild oder dem Kontext erkennbar.\n2. Satz: die benannten Größen, wie sie im Bild stehen — Achsenbeschriftungen mit Einheiten, Legendeneinträge, Tabellenspalten, Bezeichnungen.\nKeine Deutung, keine Bewertung, keine Zahlenwerte, die du nicht sicher lesen kannst; erfinde nichts. Was nicht lesbar ist, lässt du weg. Nenne die Bild- oder Tabellennummer, wenn sie im Kontext steht. Gib NUR die zwei Sätze zurück, keine Einleitung.{context}",
        "max_tokens": 150
      },
      "pos_x": 680.0,
      "pos_y": 1060.0,
      "aspects": [
        "full",
        "standard"
      ],
      "step_key": "1c2f72f7d1b682c3"
    },
    {
      "node_id": "chunk_page",
      "kind": "text.chunk",
      "label": "Passagen schneiden",
      "params": {},
      "pos_x": 1400.0,
      "pos_y": 300.0,
      "aspects": [
        "full",
        "standard"
      ],
      "step_key": "1e8980189e6dcb9e"
    },
    {
      "node_id": "compose_page",
      "kind": "text.compose",
      "label": "Seitentext",
      "params": {},
      "pos_x": 1160.0,
      "pos_y": 300.0,
      "aspects": null,
      "step_key": "251ae724b7eb9a65"
    },
    {
      "node_id": "derive",
      "kind": "attr.derive",
      "label": "Jahr ableiten",
      "params": {
        "derivations": [
          {
            "to": "year",
            "op": "year",
            "from": "test_date"
          }
        ]
      },
      "pos_x": 1560.0,
      "pos_y": 40.0,
      "aspects": null,
      "step_key": "aceb72e0893453ab"
    },
    {
      "node_id": "detect_figure",
      "kind": "pdf:figures",
      "label": "Abbildungen ausschneiden",
      "params": {},
      "pos_x": 920.0,
      "pos_y": 700.0,
      "aspects": null,
      "step_key": "c9ab475420587e12"
    },
    {
      "node_id": "divide_drawing",
      "kind": "image:drawing",
      "label": "Bilder",
      "params": {},
      "pos_x": 440.0,
      "pos_y": 900.0,
      "aspects": null,
      "step_key": "464b9dc580c7fb88"
    },
    {
      "node_id": "divide_page",
      "kind": "pdf:extract",
      "label": "Seiten",
      "params": {},
      "pos_x": 440.0,
      "pos_y": 300.0,
      "aspects": null,
      "step_key": "a249a47c33ffb5da"
    },
    {
      "node_id": "divide_picture",
      "kind": "image:extract",
      "label": "Bilder",
      "params": {},
      "pos_x": 440.0,
      "pos_y": 1060.0,
      "aspects": null,
      "step_key": "31a59d5e1bad3e0d"
    },
    {
      "node_id": "gate_figure",
      "kind": "pdf:gate",
      "label": "Grafik auf der Seite?",
      "params": {},
      "pos_x": 680.0,
      "pos_y": 700.0,
      "aspects": null,
      "step_key": "885c24967345b513"
    },
    {
      "node_id": "kind",
      "kind": "route.file",
      "label": "Dateiart",
      "params": {
        "rules": [
          {
            "id": "image",
            "field": "content_type",
            "op": "==",
            "value": "image/svg+xml"
          },
          {
            "id": "image",
            "field": "content_type",
            "op": "==",
            "value": "image/bmp"
          },
          {
            "id": "image",
            "field": "content_type",
            "op": "==",
            "value": "image/gif"
          },
          {
            "id": "image",
            "field": "content_type",
            "op": "==",
            "value": "image/jpeg"
          },
          {
            "id": "image",
            "field": "content_type",
            "op": "==",
            "value": "image/png"
          },
          {
            "id": "image",
            "field": "content_type",
            "op": "==",
            "value": "image/tiff"
          },
          {
            "id": "pdf",
            "field": "content_type",
            "op": "==",
            "value": "application/pdf"
          }
        ]
      },
      "pos_x": 200.0,
      "pos_y": 300.0,
      "aspects": null,
      "step_key": "d335e1b9297ce71b"
    },
    {
      "node_id": "meta_page",
      "kind": "llm.extract",
      "label": "Metadaten extrahieren",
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
      "pos_x": 1400.0,
      "pos_y": 60.0,
      "aspects": null,
      "step_key": "a010eb5abb69fec6"
    },
    {
      "node_id": "name",
      "kind": "attr.regex",
      "label": "Aus dem Dateinamen lesen",
      "params": {},
      "pos_x": 200.0,
      "pos_y": 40.0,
      "aspects": null,
      "step_key": "bc3e0d42b84526cf"
    },
    {
      "node_id": "ocr_page",
      "kind": "pdf:blocks_vlm",
      "label": "Schwache Scan-Seiten lesen (PaddleOCR-VL)",
      "params": {
        "model": "paddleocr-vl",
        "engine": "full"
      },
      "pos_x": 1160.0,
      "pos_y": 540.0,
      "aspects": [
        "full",
        "standard"
      ],
      "step_key": "c68d9f666b682757"
    },
    {
      "node_id": "ocr_pdf",
      "kind": "pdf:searchable",
      "label": "Durchsuchbare Fassung (OCR)",
      "params": {},
      "pos_x": 680.0,
      "pos_y": 560.0,
      "aspects": [
        "full",
        "minimal",
        "standard"
      ],
      "step_key": "b4eb0ca385fd6b81"
    },
    {
      "node_id": "ocr_text",
      "kind": "pdf:blocks_ocr",
      "label": "Scan-Seiten lesen (Tesseract)",
      "params": {},
      "pos_x": 920.0,
      "pos_y": 420.0,
      "aspects": [
        "full",
        "minimal",
        "standard"
      ],
      "step_key": "b6e4076165bed485"
    },
    {
      "node_id": "pages_page",
      "kind": "pdf:layout_route",
      "label": "Textebene brauchbar?",
      "params": {},
      "pos_x": 680.0,
      "pos_y": 300.0,
      "aspects": null,
      "step_key": "1cacec2cfeef85fe"
    },
    {
      "node_id": "project_drawing",
      "kind": "store.item",
      "label": "Bilder veröffentlichen",
      "params": {
        "embed": true,
        "model": "qwen3-embedding:8b-fp16"
      },
      "pos_x": 920.0,
      "pos_y": 900.0,
      "aspects": {
        "text": [
          "full",
          "standard"
        ],
        "vector": [
          "full",
          "standard"
        ]
      },
      "step_key": "c3ef6754ddb2057e"
    },
    {
      "node_id": "project_figure",
      "kind": "store.item",
      "label": "Abbildungen veröffentlichen",
      "params": {
        "embed": true,
        "model": "qwen3-embedding:8b-fp16"
      },
      "pos_x": 1400.0,
      "pos_y": 700.0,
      "aspects": {
        "text": [
          "full",
          "standard"
        ],
        "vector": [
          "full",
          "standard"
        ]
      },
      "step_key": "21e1b5ee996d4fe2"
    },
    {
      "node_id": "project_page",
      "kind": "store.item",
      "label": "Seiten veröffentlichen",
      "params": {
        "embed": false,
        "model": "qwen3-embedding:8b-fp16"
      },
      "pos_x": 1400.0,
      "pos_y": 180.0,
      "aspects": [
        "full",
        "minimal",
        "standard"
      ],
      "step_key": "2803820c48d6adf1"
    },
    {
      "node_id": "project_passage",
      "kind": "store.item",
      "label": "Passagen einbetten",
      "params": {
        "embed": true,
        "model": "qwen3-embedding:8b-fp16"
      },
      "pos_x": 1640.0,
      "pos_y": 300.0,
      "aspects": {
        "text": [
          "full",
          "standard"
        ],
        "vector": [
          "full",
          "standard"
        ]
      },
      "step_key": "a166ef341736946c"
    },
    {
      "node_id": "project_picture",
      "kind": "store.item",
      "label": "Bilder veröffentlichen",
      "params": {
        "embed": true,
        "model": "qwen3-embedding:8b-fp16"
      },
      "pos_x": 920.0,
      "pos_y": 1060.0,
      "aspects": {
        "text": [
          "full",
          "standard"
        ],
        "vector": [
          "full",
          "standard"
        ]
      },
      "step_key": "687cb28c310095b7"
    },
    {
      "node_id": "register",
      "kind": "attr.lookup",
      "label": "Im Auftragsregister nachschlagen",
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
      "pos_y": 560.0,
      "aspects": null,
      "step_key": "08ea66e44376d11b"
    },
    {
      "node_id": "source",
      "kind": "source.documents",
      "label": null,
      "params": {},
      "pos_x": 0.0,
      "pos_y": 300.0,
      "aspects": null,
      "step_key": "c06499e6bc68c002"
    }
  ],
  "edges": [
    {
      "from_node": "caption_drawing",
      "from_port": "out",
      "to_node": "project_drawing",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "caption_figure",
      "from_port": "out",
      "to_node": "project_figure",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "caption_picture",
      "from_port": "out",
      "to_node": "project_picture",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "chunk_page",
      "from_port": "out",
      "to_node": "project_passage",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "compose_page",
      "from_port": "out",
      "to_node": "caption_figure",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "compose_page",
      "from_port": "out",
      "to_node": "chunk_page",
      "to_port": "text",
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
      "from_node": "detect_figure",
      "from_port": "out",
      "to_node": "caption_figure",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "divide_drawing",
      "from_port": "out",
      "to_node": "caption_drawing",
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
      "to_node": "gate_figure",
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
      "to_node": "caption_picture",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "gate_figure",
      "from_port": "has_graphics",
      "to_node": "detect_figure",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "kind",
      "from_port": "image",
      "to_node": "divide_drawing",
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
      "from_node": "ocr_page",
      "from_port": "out",
      "to_node": "compose_page",
      "to_port": "text",
      "waypoints": [],
      "precedence": 1
    },
    {
      "from_node": "ocr_text",
      "from_port": "empty",
      "to_node": "ocr_page",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "ocr_text",
      "from_port": "out",
      "to_node": "compose_page",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "ocr_text",
      "from_port": "weak",
      "to_node": "compose_page",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "ocr_text",
      "from_port": "weak",
      "to_node": "ocr_page",
      "to_port": "in",
      "waypoints": []
    },
    {
      "from_node": "pages_page",
      "from_port": "native",
      "to_node": "compose_page",
      "to_port": "text",
      "waypoints": []
    },
    {
      "from_node": "pages_page",
      "from_port": "vlm",
      "to_node": "ocr_text",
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
    }
  ]
}
```
