# Deep multimodal RAG

The expensive one among the methods the methods report sets side by side: the same search as in [text RAG](text-rag) — keyword and vector, fusion, reranker, answering model —, but the corpus knows more beforehand. Every page, every diagram, every table and every photograph has been read with the full capability of a large vision model: axes, curve values, table cells, structure, findings on photos. The pipeline is stored under the name "Tiefes multimodales RAG". This file is **generated** — from `tools/seed_deep_multimodal_pipeline.py`, prose and graph from the same script, so that the two cannot drift apart.

## The method in one paragraph

The page text stays what it is: the PDF's text layer, for scans the OCR (Tesseract per block, PaddleOCR-VL for the weakly read pages, Tesseract also for the searchable copy). No model overwrites it — that holds in every pipeline and here all the more, because `1.4301` and `1.4310` are two different steels. What the vision model says about the page becomes **an item of its own beside the text** (`mpa/analysis`, the "deep reading"): Markdown under fixed headings — structure, tables, diagrams with reading accuracy, photos, references, uncertain —, grounded in the page text as the binding source of every number. The deep reading is published and embedded like a page; a hit in it is reported at the page and opens the page. On top come the evidence units of the document graph (the deep model links the blocks, the machine assembles the units), image vectors for every page and every crop, and per figure a deep reading of the crop under the same rule.

## What is computed ahead

| What | Nodes | Model | Scope (aspect) |
|---|---|---|---|
| Divide into pages, read the text layer | `pdf:extract`, `pdf:layout_route`, `pdf:blocks` | — | all levels |
| Read scan pages block by block | `pdf:blocks_ocr` | Tesseract | all levels |
| Read weak scan pages once more | `pdf:blocks_vlm` | `paddleocr-vl` | standard, full |
| Searchable copy of a scan | `pdf:route` → `pdf:searchable` | Tesseract | all levels |
| Publish the page text, page vector | `store.item` | `qwen3-embedding:8b-fp16` | text: all levels; vector: standard, full |
| Metadata | `llm.extract` → `attr.derive` → `store.attributes` | `qwen3.8-27b-int4` | follows the attributes (all levels) |
| Link blocks semantically | `docgraph.link` | `qwen3.8-27b-fp8` (sees the page image) | full |
| Assemble and embed evidence units | `docgraph.assemble`, `embed.evidence` | `qwen3-embedding:8b-fp16` | full |
| **Read the page in depth** | `vision.analyze` → `store.item` | `qwen3.8-27b-fp8`, vector `qwen3-embedding:8b-fp16` | full |
| Embed the page image | `embed.visual` | `qwen3-vl-embedding-8b` | full |
| Find figures and tables | `pdf:gate` → `pdf:figures` | — | follows its consumers |
| Structure of a figure (axes, cells) | `vision.structure` | `paddleocr-vl` | full |
| **Read the figure in depth** | `vision.describe` (own prompt, 800 tokens) → `store.item` | `qwen3.8-27b-fp8`, vector `qwen3-embedding:8b-fp16` | full |
| Embed the figure as an image | `embed.visual` | `qwen3-vl-embedding-8b` | full |
| Image files (image plugin) | `image:extract` → `vision.describe` → `store.item`, `embed.visual` | `qwen3.8-27b-fp8`, `qwen3-embedding:8b-fp16`, `qwen3-vl-embedding-8b` | full |

A project at level `full` (or `*`) gets everything; at `standard` the pipeline runs as text RAG (page text, page vector, metadata, searchable copy, PaddleOCR-VL for weak scan pages), and there are no figures and no deep readings; at `minimal` as plain text with metadata, without any model that looks at a picture. The deep steps are capped so that a report for which nobody ordered the expensive reading does not get it — and so that a comparison of the methods runs on a project at `full`.

## At question time

Retrieval mode `hybrid`: the tolerant keyword search over the page text, one keyword arm per deep-reading type (the hit is reported at the page), one vector arm per channel — pages, deep readings, evidence units —, plus the image vectors of the pages; all fused by RRF onto the address of the page. Behind the fusion the cross-encoder `qwen3-reranker-8b` reorders the 30 best candidates; for a hit from a deep reading it reads the words that matched first, then the start of the page. The figure search fuses keyword, text vector and image vector per crop and reorders with the multimodal reranker `qwen3-vl-reranker-8b`, which sees the crop itself (drawn by the PDF plugin, `visuals.png`). The answering model is not part of the pipeline: it is chosen for the research and is the same for every method.

## Models and services

`MPA_OPENAI_COMPAT_MODELS` maps the names in the tool onto the model services; the service names in the table are examples from one deployment.

| Role | Name in the tool | Service (example) |
|---|---|---|
| deep document vision model | `qwen3.8-27b-fp8` | vLLM `qwen38-vision-server` (Qwen/Qwen3.8-27B-FP8, Apache 2.0) |
| multimodal reranker | `qwen3-vl-reranker-8b` | vLLM pooling runner `qwen3-vl-reranker-server` (Qwen/Qwen3-VL-Reranker-8B, Apache 2.0) |
| text reranker | `qwen3-reranker-8b` | vLLM `qwen3-reranker-server` |
| image embedding | `qwen3-vl-embedding-8b` | vLLM `qwen3-vl-embed-server` (single-vector model, fits `item_visual_vectors`) |
| text embedding | `qwen3-embedding:8b-fp16` | Ollama tag or a mapped vLLM service |
| metadata | `qwen3.8-27b-int4` | vLLM `qwen38-chat-server` (the chat model) |
| block OCR, structure extraction | `paddleocr-vl` | vLLM `paddleocr-vl-server` + parser |

Why Qwen3.8-27B in FP8 and not a "40+ B" model: a survey of the state of the art showed that the current model generation has overtaken the size mark — Qwen3.5-27B beats Qwen3-VL-235B on every document column, and Qwen3.8-27B, with OmniDocBench 1.5 = 91.1 and CharXiv-RQ = 83.7, is the strongest open model that fits on an A100 80 GB; FP8 loads on the A100 as W8A16 (nearly lossless). The only ≥ 40 B model on one card (Qwen3.5-122B-A10B, GPTQ-Int4) is weaker on documents and leaves too little KV space for whole-page images. The chat stays on `qwen3.8-27b-int4`, the deep reading gets its own service on its own card, so that the two do not compete for the card.

## What it costs

Example corpus: about 10,000 pages and about 12,000 detected figures and tables. Per call one image (~1,600 tokens in the tool's prompt estimate) plus page text and instruction in the prompt; the output is capped (`max_tokens`).

| Step | Calls | Output tokens | Prompt tokens (approx.) | Hours at 400 tok/s output |
|---|---|---|---|---|
| `vision.analyze` (pages) | 10,000 | 15.0 M | 38.0 M | 10.4 |
| `vision.describe` (crops) | 12,000 | 9.6 M | 33.6 M | 6.7 |
| `docgraph.link` (pages) | 10,000 | 6.0 M | 36.0 M | 4.2 |
| **Total deep VLM** | | **30.6 M** | **107.6 M** | **21** |

The 400 tok/s are an **assumption** about the throughput of the FP8 service under batch load (`--max-num-seqs 8`); what has been measured is only the single stream of the INT4 variant with MTP (105 tok/s). At 105 tok/s single-stream it would be about 81 hours, plus the prefill of the images (the image encoder is the more expensive part of a page call and is not in the table). The embeddings (`qwen3-embedding:8b-fp16` over pages, deep readings, evidence units and crops; `qwen3-vl-embedding-8b` over 22,000 images, one call per image) cost hours beside that, not days.

## Left out on purpose

- A review cascade (`llm.classify`, `llm.review`, `llm.crosscheck`, `human.review`): it is quality control of the description, not part of the retrieval, and it would make the methods differ in a variable that has nothing to do with "reading in depth".
- Multi-vector retrievers (late interaction: VultronRetrieverPrime, rank 1 on ViDoRe v3): they need an index other than `item_visual_vectors` (one vector per item) and are out of reach here; `qwen3-vl-embedding-8b` is the strongest single-vector model available.
- Having the vision model rewrite the page text: a model that rewrites whole pages can change digits unnoticed; the page text therefore stays the text layer or the OCR.

## Creating and importing

```bash
uv run python tools/seed_deep_multimodal_pipeline.py --start --activate \
    --lang en --export docs/develop/pipelines/deep-multimodal.md
# without a running deployment, only graph and document:
uv run python tools/seed_deep_multimodal_pipeline.py --offline \
    --lang en --export docs/develop/pipelines/deep-multimodal.md
```

Prerequisites: the model services run and are listed in `MPA_OPENAI_COMPAT_MODELS`, `qwen3-embedding:8b-fp16` is available. The JSON block at the end can also be read in with `tools/export_pipeline.py --import`; the fingerprints are checked against the ones that came with it. What follows below is the export of the index in the form `mpa.pipeline/1`.

---

## Pipeline "Tiefes multimodales RAG"

Every page, every diagram, every table and every photograph read in depth by the strongest document vision model on one A100: the deep reading as an item of its own beside the binding page text, evidence units, image vectors for pages and figures, cross-encoder and multimodal reranker behind the fusion

Exported from the index (format `mpa.pipeline/1`). Retrieval mode `hybrid`, 32 nodes, 41 edges.

This file is **generated** — the index is the source, not the other way round. Regenerate with:

```bash
uv run python tools/export_pipeline.py --name "Tiefes multimodales RAG" --lang en -o <file>
```

Models required at the orchestrator: `paddleocr-vl`, `qwen3-embedding:8b-fp16`, `qwen3-vl-embedding-8b`, `qwen3.8-27b-fp8`, `qwen3.8-27b-int4`.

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

## Edges

`Output` is the port of the source node; `Input` the port of the target node — `in` brings the items, `text` the item text.

| From | Output | To | Input | Precedence |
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

### `docgraph.assemble`

Group `detect`, content type `mpa/file`, produces `mpa/evidence`.

Inputs: `in` · Outputs: `out`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `max_unit_chars` | int | 2000 | yes |
| `min_unit_chars` | int | 80 | yes |
| `table_rows` | bool | true | yes |
| `max_rows_per_table` | int | 40 | yes |
| `section_units` | bool | true | yes |
| `section_excerpt_chars` | int | 700 | yes |
| `max_context_chars` | int | 600 | yes |
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

### `docgraph.link`

Group `model`, content type `*part`.

Inputs: `in` · Outputs: `out`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `model` | vision_model | "qwen3.8-unsloth:27b-q8_0" | yes |
| `prompt` | prompt | "Du analysierst den semantischen Aufbau einer Seite eines D… | yes |
| `excerpt_chars` | int | 240 | yes |
| `num_ctx` | int | 16384 | yes |
| `max_tokens` | int | 2500 | yes |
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

### `embed.evidence`

Group `embed`, content type `mpa/file`.

Inputs: `in` · Outputs: `out`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `model` | embed_model | "nemotron-3-embed:8b" | yes |
| `num_ctx` | int | 8192 | yes |
| `max_chars` | int | 3000 | yes |
| `include_context` | bool | true | yes |
| `batch` | int | 16 | no |
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

### `embed.visual`

Group `embed`, content type `*visual`.

Inputs: `in` · Outputs: `out`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `model` | embed_model | "qwen3-vl-embedding-8b" | yes |
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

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

### `pdf:blocks`

Group `ingest`, content type `mpa/page`, produces `pdf/block`.

Inputs: `in` · Outputs: `out`, `empty`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `heading_scale` | float | 1.15 | yes |
| `tables` | bool | true | yes |
| `max_blocks` | int | 200 | yes |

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

### `text.compose`

Group `ingest`, content type `*part`.

Inputs: `text` · Outputs: `out`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `batch_size` | int | 64 | no |
| `min_batch` | int | 1 | no |
| `priority` | float | 1.0 | no |
| `max_attempts` | int | 3 | no |

### `vision.analyze`

Group `model`, content type `*part`, produces `mpa/analysis`.

Inputs: `in`, `text` · Outputs: `out`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `model` | vision_model | "qwen3.8-27b-fp8" | yes |
| `prompt` | prompt | "Du siehst EINE Seite eines Dokuments als Bild.{holdings} U… | yes |
| `context_chars` | int | 6000 | yes |
| `dpi` | int | 150 | yes |
| `dpi_scan` | int | 200 | yes |
| `scan_chars` | int | 50 | yes |
| `num_ctx` | int | 32768 | yes |
| `max_tokens` | int | 1500 | yes |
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

### `vision.structure`

Group `model`, content type `*described`.

Inputs: `in`, `text` · Outputs: `out`, `error`

| Parameter | Type | Default | Fingerprint |
|---|---|---|---|
| `model` | vision_model | "paddleocr-vl" | yes |
| `prompt_table` | prompt | "Table Recognition:" | yes |
| `prompt_figure` | prompt | "OCR:" | yes |
| `num_ctx` | int | 12288 | yes |
| `max_tokens` | int | 800 | yes |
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
