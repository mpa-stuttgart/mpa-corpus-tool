# Pipeline "Text-RAG"

Textbook text RAG: passages with a context line, hybrid search (BM25 + vector, RRF fusion), cross-encoder reranking; figures only with a short caption from a small vision model

Exported from the index (format `mpa.pipeline/1`). Retrieval mode `hybrid`, 27 nodes, 35 edges.

This file is **generated** — the index is the source, not the other way round. Regenerate with:

```bash
uv run python tools/export_pipeline.py --name "Text-RAG" --lang en -o <file>
```

Models required at the orchestrator: `paddleocr-vl`, `qwen3-embedding:8b-fp16`, `qwen3-vl:8b`, `qwen3.8-27b-int4`.

## The method

**Approach.** Textbook text RAG — the reference method of the RAG literature,
built locally and carefully: document text in passages, passages as vectors,
hybrid search, cross-encoder reranking, an answer with citations. No large
vision model, no document graph, no image vectors, no quality cascade.
Figures only get a short caption from a small model, so that a diagram can at
least be found by its words. It is one of the methods the methods report sets
side by side; the expensive counterpart is
[deep multimodal RAG](deep-multimodal).

**What is precomputed (once per report).**

1. *Text.* `pdf:extract` divides the report into pages and reads the text
   layer. `pdf:layout_route` checks per page whether that text layer is usable
   (enough characters, not damaged). What it does not carry — a scan, a
   scanned annex, a broken encoding — `pdf:blocks_ocr` reads with Tesseract,
   without a model and at every level: from the searchable copy of the file
   where there is one, otherwise with the same recognition itself. What
   Tesseract read only weakly or not at all (outputs `weak` and `empty`),
   `pdf:blocks_vlm` reads once more with PaddleOCR-VL from level `standard` up
   (vLLM `paddleocr-vl`, engine `full`: layout detection and recognition per
   region in one call). `text.compose` makes ONE reading per page out of it:
   the text layer where it carries, the OCR otherwise — and where PaddleOCR-VL
   has read, its reading wins, because its edge has the higher precedence.
   **Why two OCR steps:** Tesseract costs no GPU and makes every scan
   findable by its words already at the lowest level; PaddleOCR-VL reads scans
   considerably better (Real5-OmniDocBench) and is therefore used where
   Tesseract fails. The searchable copy (`pdf:searchable`, Tesseract, CPU,
   only scanned files via `pdf:route`) also serves the reader: the yellow
   highlight of a hit needs a text layer under the pixels, which PaddleOCR-VL
   does not write into the file.
2. *Pages.* `store.item` publishes every page with its full text — keyword
   index and `read_page` —, **without a vector** (`embed: false`).
3. *Passages.* `text.chunk` cuts the page reading without a model into
   passages of 1,500 characters with 200 characters of overlap (paragraph
   boundary before sentence boundary before a hard cut; a remainder under 200
   characters goes to the previous passage). Each passage is an item under its
   page (`mpa/passage`), verbatim, never rewritten. With it comes a
   deterministic context line — "Bericht Beispielbericht_A, S. 7, Abschnitt:
   3.2 Zugversuch" (report, page, section) — as its label; that is
   "contextual retrieval" without a model. `store.item` publishes the passage
   and embeds context line and text together (`qwen3-embedding:8b-fp16`,
   4,096 dimensions).
   **Passages carry the vectors, pages the full text and `read_page`** — no
   page vector, so no second vector over the same text.
4. *Figures.* `pdf:gate` → `pdf:figures` crops figures and tables;
   `vision.describe` with `qwen3-vl:8b` writes a two-sentence caption (kind,
   subject, named quantities and axes — no interpretation, no invented
   numbers, at most 150 tokens); `store.item` publishes and embeds it. Image
   files (image plugin) get the same caption.
5. *Attributes.* `llm.extract` with `qwen3.8-27b-int4` reads customer, test
   date, test object, materials, methods, standards and a summary from the
   first and last pages (`_SEED_ASK`), `attr.regex`/`attr.lookup` the file
   name and the order register, `attr.derive` the year, and
   `store.attributes` turns them into filters and `document_info`.

**What happens at question time.** Retrieval mode `hybrid`: the keyword
ladder (BM25 over the pages) and one dense arm per vector channel — passages,
whose hits are reported at their page (`_at_passage`), and captions — are
fused onto the page by reciprocal rank fusion (the same page from BM25 and
from three passages is ONE find). The best 30 go to the cross-encoder
`qwen3-reranker-8b` (vLLM `/v1/rerank`), which reorders them; the best eight
go to the agent, which continues with `read_page`, `search_document`,
`find_figures` and `document_info` and answers with page citations. The
question is embedded with the same embedding model as the passages (the
instruction prefix of the Qwen3-Embedding family, `embed.format_for_model`).

**Analysis scope (levels).** `minimal`: page text (text layer or Tesseract),
the searchable copy of scans, attributes — everything searchable, no vector,
no vision model. `standard` and `full`: in addition PaddleOCR-VL for the
weakly read scan pages, passages with vectors and captions with vectors.
`full` buys nothing beyond `standard` here; the level stays so that a project
can switch between pipelines without setting its scope again.

**What it costs (example corpus: about 10,000 pages, about 12,000 detected
figures and tables, a few dozen scans; one A100 80 GB per service).**

| Step | Model | Volume | Estimate |
|---|---|---|---|
| Embed passages | `qwen3-embedding:8b-fp16` (Ollama) | ~25,000 passages, ~8 M tokens incl. overlap and context line | ~1 h at ~2,200 tokens/s (measured on an embedding model of the same size class) |
| Captions | `qwen3-vl:8b` (Ollama) | ~12,000 crops, each ~1,600 image tokens + 150 answer tokens | 6–12 h on Ollama (1,000–2,000 crops/h for an 8 B model; measured for 27–35 B: 600/h), 5–8 h on vLLM (1,500–2,500/h) |
| Embed captions | `qwen3-embedding:8b-fp16` | ~12,000 × ~60 tokens | ~10 min |
| Read scan pages | Tesseract (CPU), then `paddleocr-vl` (vLLM) for the weak ones | ~1,500–2,500 pages (a few dozen scans, an estimated 40–65 pages per report) | Tesseract: hours on the CPU; PaddleOCR-VL: at most 1–3 h at 2–5 s per page |
| Searchable copy | Tesseract (CPU) | a few dozen files | hours on the CPU, no GPU |
| Attributes | `qwen3.8-27b-int4` (vLLM, warm) | one call per report of ~5,000 prompt tokens | < 1 h |

About 10–20 GPU hours in all, the text part alone under two hours — the
captions are the item that counts. No step sees a whole page as an image;
that is the difference to the [deep multimodal method](deep-multimodal).

**Required models.** `qwen3-embedding:8b-fp16` and `qwen3-vl:8b` as Ollama
tags or mapped onto vLLM services through `MPA_OPENAI_COMPAT_MODELS`;
`qwen3.8-27b-int4`, `qwen3-reranker-8b` and `paddleocr-vl` on vLLM through
`MPA_OPENAI_COMPAT_MODELS`. All names are parameters of the script (`--embed`,
`--reranker`, `--caption-model`, `--meta-model`, `--ocr-model`).

## Import

Two ways, both expect the JSON block at the end of this file:

1. **In this application** — creates the pipeline or replaces the graph of one with the same name:

   ```bash
   uv run python tools/export_pipeline.py --import <file> [--name NAME] [--activate]
   ```

2. **Through the API** — `POST /api/admin/pipelines` with `{name, description, retrieval, nodes, edges}` from the block (leave out `step_key` and `exported_at`, both are derived).

The fingerprints are recomputed on import and checked against the ones that came with the file. If they match, the imported pipeline shares the results already stored; if one differs, the node defaults of the two installations differ and that step computes again.

## Flow

In dependency order. Parameters that are not set run on the node type's default (see Node types).

| # | Node | Type | Label | Scope | Parameters set |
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

## Edges

`Output` is the port of the source node; `Input` the port of the target node — `in` brings the items, `text` the item text.

| From | Output | To | Input | Precedence |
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

## Node types

Only the ones used here. "Fingerprint" = the parameter goes into the `step_key`, so changing it changes the key and forces a recomputation.

### `attr.derive`

Group `detect`, content type `mpa/file`.

Inputs: `in` · Outputs: `out`, `unmatched`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `derivations` | derivations | [] | yes |
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

### `attr.lookup`

Group `detect`, content type `mpa/file`.

Inputs: `in` · Outputs: `out`, `unmatched`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `reference` | select | "register" | yes |
| `source_field` | string | "mpa_no" | yes |
| `match` | select | "longest_prefix" | yes |
| `normalize` | select | "digits" | yes |
| `min_length` | int | 4 | yes |
| `mapping` | mapping | [{"from": "order_no", "to": "order_no"}, {"from": "project"… | yes |
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

### `attr.regex`

Group `detect`, content type `mpa/file`.

Inputs: `in` · Outputs: `out`, `unmatched`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `source` | select | "filename" | yes |
| `patterns` | patterns | [] | yes |
| `cleanup` | cleanup | [] | yes |
| `stop_after_match` | bool | false | yes |
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

### `image:drawing`

Group `ingest`, content type `mpa/file`, produces `image/drawing`.

Inputs: `in` · Outputs: `out`, `error`

### `image:extract`

Group `ingest`, content type `mpa/file`, produces `image/picture`.

Inputs: `in` · Outputs: `out`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `max_megapixels` | float | 400.0 | yes |

### `llm.extract`

Group `model`, content type `mpa/file`.

Inputs: `in`, `text` · Outputs: `out`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `model` | model | "qwen3.8-unsloth:27b-q8_0" | yes |
| `prompt` | prompt | "Du extrahierst Metadaten aus einem Dokument.{holdings} Unt… | yes |
| `max_page_chars` | int | 4000 | yes |
| `max_total_chars` | int | 14000 | yes |
| `fulltext_page_limit` | int | 8 | yes |
| `ask` | ask | [] | yes |
| `show_aliases` | bool | false | yes |
| `num_ctx` | int | 16384 | yes |
| `max_tokens` | int | 2000 | yes |
| `temperature` | float | 0.2 | yes |
| `top_p` | float | 0.9 | yes |
| `top_k` | int | 20 | yes |
| `min_p` | float | 0.05 | yes |
| `repeat_penalty` | float | 1.0 | yes |
| `repeat_last_n` | int | 0 | yes |
| `presence_penalty` | float | 0.0 | yes |
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

### `pdf:blocks_ocr`

Group `ingest`, content type `mpa/page`, produces `pdf/block`.

Inputs: `in` · Outputs: `out`, `weak`, `empty`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `lang` | string | "deu" | yes |
| `dpi` | int | 200 | yes |
| `heading_scale` | float | 1.15 | yes |
| `max_blocks` | int | 200 | yes |
| `weak_on_tables` | bool | true | yes |
| `min_word_share` | float | 0.6 | yes |

### `pdf:blocks_vlm`

Group `model`, content type `mpa/page`, produces `pdf/block`.

Inputs: `in` · Outputs: `out`, `empty`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `model` | vision_model | "paddleocr-vl" | yes |
| `engine` | select | "full" | yes |
| `lang` | string | "deu" | yes |
| `dpi` | int | 200 | yes |
| `prompt_text` | prompt | "OCR:" | yes |
| `prompt_table` | prompt | "Table Recognition:" | yes |
| `prompt_formula` | prompt | "Formula Recognition:" | yes |
| `heading_scale` | float | 1.15 | yes |
| `max_blocks` | int | 200 | yes |
| `num_ctx` | int | 12288 | yes |
| `max_tokens` | int | 1200 | yes |

### `pdf:extract`

Group `ingest`, content type `mpa/file`, produces `mpa/page`.

Inputs: `in` · Outputs: `out`, `empty`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `skip_empty` | bool | true | yes |

### `pdf:figures`

Group `detect`, content type `mpa/page`, produces `pdf/figure`.

Inputs: `in` · Outputs: `out`, `empty`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `min_area_frac` | float | 0.03 | yes |
| `max_area_frac` | float | 0.85 | yes |
| `min_points` | int | 24 | yes |
| `min_pixels` | int | 64 | yes |
| `tables` | bool | true | yes |
| `min_table_cells` | int | 4 | yes |
| `max_items` | int | 12 | yes |
| `dpi` | int | 150 | yes |

### `pdf:gate`

Group `detect`, content type `mpa/page`.

Inputs: `in` · Outputs: `has_graphics`, `text_only`, `error`

### `pdf:layout_route`

Group `flow`, content type `mpa/page`.

Inputs: `in` · Outputs: `native`, `vlm`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `min_chars` | int | 32 | yes |
| `max_garbled` | float | 0.15 | yes |

### `pdf:route`

Group `flow`, content type `mpa/file`.

Inputs: `in` · Outputs: `text`, `scan`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `min_avg_chars` | int | 50 | yes |

### `pdf:searchable`

Group `ingest`, content type `mpa/file`.

Inputs: `in` · Outputs: `out`, `skipped`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `lang` | string | "deu" | yes |
| `dpi` | int | 200 | yes |
| `min_avg_chars` | int | 50 | yes |

### `route.file`

Group `flow`, content type `mpa/file`.

Inputs: `in` · Outputs: `other`, further outputs from `rules`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `rules` | file_routes | [] | yes |
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

### `source.documents`

Group `ingest`, content type `mpa/file`, only once per pipeline.

Inputs: — · Outputs: `out`

### `store.attributes`

Group `projection`, content type `mpa/file`, only once per pipeline.

Inputs: `in` · Outputs: `out`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `fields` | fields | [] | yes |
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

### `store.item`

Group `projection`, content type `*item`, only once per pipeline.

Inputs: `text` · Outputs: `out`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `embed` | bool | true | yes |
| `model` | embed_model | "qwen3-embedding:4b" | yes |
| `num_ctx` | int | 8192 | yes |
| `min_chars` | int | 1 | yes |
| `max_chars` | int | 6000 | yes |
| `batch` | int | 16 | no |
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

### `text.chunk`

Group `detect`, content type `*part`, produces `mpa/passage`.

Inputs: `text` · Outputs: `out`, `empty`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `target_chars` | int | 1500 | yes |
| `overlap_chars` | int | 200 | yes |
| `min_chars` | int | 200 | yes |
| `context` | bool | true | yes |
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

### `text.compose`

Group `ingest`, content type `*part`.

Inputs: `text` · Outputs: `out`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

### `vision.describe`

Group `model`, content type `*described`.

Inputs: `in`, `text` · Outputs: `out`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `model` | vision_model | "qwen3.6:35b-a3b" | yes |
| `prompt` | prompt | "Du siehst eine einzelne {kind_label} aus einem Dokument.{h… | yes |
| `context_chars` | int | 2400 | yes |
| `num_ctx` | int | 12288 | yes |
| `max_tokens` | int | 600 | yes |
| `temperature` | float | 0.6 | yes |
| `top_p` | float | 0.95 | yes |
| `top_k` | int | 20 | yes |
| `min_p` | float | 0.0 | yes |
| `repeat_penalty` | float | 1.1 | yes |
| `repeat_last_n` | int | 64 | yes |
| `presence_penalty` | float | 1.0 | yes |
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

## Graph (machine-readable)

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
