#!/usr/bin/env python3
"""Create the "Text-RAG" analysis pipeline — the textbook method, done locally.

The reference method of the RAG literature, and one of the methods the
methods report compares: the document TEXT is cut into passages, the passages are embedded, a question is answered by a
hybrid search (BM25 over the pages, dense over the passages, fused by RRF), a
cross-encoder reranker orders the fused candidates, and the agent answers with
citations. Figures get a short caption from a SMALL vision model so that a
diagram is at least findable by words. No large VLM anywhere, no document
graph, no visual embeddings, no quality cascade.

    report PDF
      -> pdf:extract         pages, with the text layer as their first reading
      -> pdf:layout_route    per page: text layer usable? -> native | vlm
      -> pdf:blocks_ocr      (vlm) Tesseract reads the page — a scan, an
                             annex, a broken encoding — at every level
      -> pdf:blocks_vlm      (weak | empty) PaddleOCR-VL reads again what
                             Tesseract read weakly, from standard up
      -> text.compose        ONE reading per page (OCR beats the text layer
                             exactly where the router sent the page there)
      -> store.item          pages: published, NOT embedded (full text, FTS,
                             `read_page`)
      -> text.chunk          passages of ~1,500 characters with 200 overlap,
                             a context line (report, page, nearest heading)
      -> store.item          passages: published and embedded — the vectors
      -> llm.extract         metadata (customer, date, materials, standards)
      -> attr.derive / store.attributes   the year, the facets, the filters
      -> pdf:route -> pdf:searchable      the searchable copy of a scan, for
                                          the reader's highlighting
      -> pdf:gate -> pdf:figures -> vision.describe (small VLM, two sentences)
      -> store.item          figures: caption published and embedded
    image file (if the image plugin is enabled)
      -> image:extract -> vision.describe -> store.item

Query time: `retrieval = hybrid`, `retrieval_params = {reranker_model,
rerank_candidates: 30}` — BM25 (search ladder over the pages) + one dense arm
per vector channel (passages, folded onto their pages; figure captions) → RRF
→ the cross-encoder over the fused 30 → the agent's tools.

Models, as the deployment names them (all CLI parameters):

  --embed          qwen3-embedding:8b-fp16   Ollama tag, the passage and
                                             caption vectors; the query is
                                             embedded with the same one
  --reranker       qwen3-reranker-8b         vLLM `/v1/rerank`, a
                                             MPA_OPENAI_COMPAT_MODELS name
  --caption-model  qwen3-vl:8b               Ollama tag, the small VLM
  --meta-model     qwen3.8-27b-int4          vLLM, the warm chat model
  --ocr-model      paddleocr-vl              vLLM, the scan reader

Nothing here is validated against the model store: a tag that is not pulled
yet is a step that waits at the orchestrator, not a graph that fails.

    uv run python tools/seed_text_rag_pipeline.py [--name NAME] [--start]
        [--activate] [--export docs/de/develop/pipelines/text-rag.md]
    uv run python tools/seed_text_rag_pipeline.py --lang en \
        --export docs/develop/pipelines/text-rag.md

`--export` writes the pipeline document (`mpa.pipeline/1`: the prose of this
method plus the generated tables and the JSON block) so that prose and graph
cannot drift — the document is generated, never edited by hand. `--lang`
picks the language of its prose: German for `docs/de/`, English for the docs
root; the graph block is the same in both.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python" / "app"))
sys.path.insert(0, str(ROOT / "tools"))

from backend.data import connect                    # noqa: E402
from mpa_corpus import content                      # noqa: E402
from mpa_corpus import graph as pipelines           # noqa: E402
from mpa_corpus import nodes as node_types          # noqa: E402
from mpa_corpus import plugins as contract          # noqa: E402
from mpa_corpus import runs as runs_data            # noqa: E402
from mpa_corpus.graph import (_SEED_ASK, _SEED_DERIVATIONS,   # noqa: E402
                              _SEED_FIELDS)

NAME = "Text-RAG"
DESCRIPTION = ("Text-RAG nach Lehrbuch: Passagen mit Kontextzeile, hybride "
               "Suche (BM25 + Vektor, RRF-Fusion), Cross-Encoder-Reranking; "
               "Abbildungen nur mit kurzer Bildunterschrift eines kleinen "
               "Sehmodells")
#: The description in English, for the English page only: the stored one is
#: the German above.
DESCRIPTION_EN = ("Textbook text RAG: passages with a context line, hybrid "
                  "search (BM25 + vector, RRF fusion), cross-encoder "
                  "reranking; figures only with a short caption from a small "
                  "vision model")

EMBED_MODEL = "qwen3-embedding:8b-fp16"
RERANKER_MODEL = "qwen3-reranker-8b"
RERANK_CANDIDATES = 30
CAPTION_MODEL = "qwen3-vl:8b"
META_MODEL = "qwen3.8-27b-int4"
OCR_MODEL = "paddleocr-vl"

PDF = "application/pdf"

#: What the small vision model is asked for: a CAPTION, not an analysis. Two
#: sentences, the kind and the named quantities, nothing read off a curve.
#: The placeholders are the ones `vision.describe` DECLARES (`{kind_label}`,
#: `{context}`, `{structure}`); `graph.validate` refuses any other.
CAPTION_PROMPT = (
    "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} "
    "Schreibe eine kurze "
    "Bildunterschrift in genau zwei Sätzen, damit die {kind_label} über "
    "Wörter auffindbar wird:\n"
    "1. Satz: die Art (Diagramm, Foto, Zeichnung, Skizze, Datentabelle) und "
    "was dargestellt ist — Probe, Material, Prüfung, Bauteil —, soweit aus "
    "dem Bild oder dem Kontext erkennbar.\n"
    "2. Satz: die benannten Größen, wie sie im Bild stehen — "
    "Achsenbeschriftungen mit Einheiten, Legendeneinträge, Tabellenspalten, "
    "Bezeichnungen.\n"
    "Keine Deutung, keine Bewertung, keine Zahlenwerte, die du nicht sicher "
    "lesen kannst; erfinde nichts. Was nicht lesbar ist, lässt du weg. Nenne "
    "die Bild- oder Tabellennummer, wenn sie im Kontext steht. Gib NUR die "
    "zwei Sätze zurück, keine Einleitung.{context}"
)
CAPTION_MAX_TOKENS = 150

#: The tiers a project chooses (`graph.SEED_LEVELS`). Vectors, captions and
#: PaddleOCR-VL are what `standard` buys; `minimal` still publishes every
#: text, so a scan read by Tesseract is searchable by its words at every
#: level — and no vision model runs there.
ALL_TIERS = list(pipelines.TIERS)
VECTOR_TIERS = [pipelines.TIER_STANDARD, pipelines.TIER_FULL]

LAYOUT = {
    "source": (0, 300), "kind": (200, 300),
    "name": (200, 40), "register": (440, 40), "attributes": (1800, 40),
    "derive": (1560, 40),
    "divide_page": (440, 300), "pages_page": (680, 300),
    "ocr_text": (920, 420), "ocr_page": (1160, 540),
    "compose_page": (1160, 300),
    "project_page": (1400, 180), "chunk_page": (1400, 300),
    "project_passage": (1640, 300), "meta_page": (1400, 60),
    "route_pdf": (440, 560), "ocr_pdf": (680, 560),
    "gate_figure": (680, 700), "detect_figure": (920, 700),
    "caption_figure": (1160, 700), "project_figure": (1400, 700),
}
_IMAGE_ROW = 900


def _pos(node_id: str, row: int = 0) -> tuple[int, int]:
    if node_id in LAYOUT:
        return LAYOUT[node_id]
    order = ("divide", "caption", "project")
    role = node_id.split("_", 1)[0]
    x = 440 + 240 * (order.index(role) if role in order else 3)
    return (x, _IMAGE_ROW + 160 * row)


def retrieval_params(reranker: str = RERANKER_MODEL,
                     candidates: int = RERANK_CANDIDATES) -> dict | None:
    """The query-time half of the method: which cross-encoder orders the fused
    candidates, and how many it sees. None when no reranker is named."""
    reranker = (reranker or "").strip()
    if not reranker:
        return None
    return {"reranker_model": reranker, "rerank_candidates": int(candidates)}


class _Drawing:
    """The graph being drawn: node and edge dicts in the order they are
    added, each node at its place on the canvas (`_pos`)."""

    def __init__(self) -> None:
        self.nodes: list[dict] = []
        self.edges: list[dict] = []

    def node(self, node_id: str, kind: str, params: dict | None = None,
             label: str | None = None, aspects: object = None,
             row: int = 0) -> str:
        x, y = _pos(node_id, row)
        self.nodes.append({"node_id": node_id, "kind": kind,
                           "params": params or {}, "pos_x": x, "pos_y": y,
                           "label": label, "aspects": aspects})
        return node_id

    def edge(self, a: str, b: str, port: str = "out", into: str = "in",
             precedence: int = 0) -> None:
        self.edges.append({"from_node": a, "from_port": port, "to_node": b,
                           "to_port": into,
                           **({"precedence": precedence} if precedence else {})})


def _port_for(media: str) -> str:
    return contract.claimant_of(media, "") or media.split("/", 1)[0]


def _pdf_divider() -> tuple[str, str]:
    """The part type a PDF is divided into, and the step that divides it."""
    pdf_part = contract.subdivides(PDF)
    if not pdf_part:
        raise SystemExit("no plugin divides application/pdf — enable the PDF "
                         "plugin (MPA_PLUGINS) before seeding this pipeline")
    divider = contract.produces(pdf_part)
    if not divider:
        raise SystemExit(f"no step produces {pdf_part}")
    return pdf_part, divider


def _parts_by_type() -> dict[str, list[str]]:
    """Every kind of file somebody divides, and by which media types: the
    router gives each file exactly one branch, like the seed graph."""
    by_part: dict[str, list[str]] = {}
    for media, part_type in contract.subdivided_types():
        by_part.setdefault(part_type, []).append(media)
    return by_part


def _draw_attributes(g: _Drawing) -> None:
    g.node("source", "source.documents")
    g.node("name", "attr.regex", label="Aus dem Dateinamen lesen")
    g.node("register", "attr.lookup", label="Im Auftragsregister nachschlagen")
    g.node("attributes", "store.attributes",
           {"fields": [dict(f) for f in _SEED_FIELDS]},
           "Merkmale übernehmen", aspects=ALL_TIERS)
    g.edge("source", "name")
    g.edge("name", "register")
    g.edge("register", "attributes")
    g.edge("name", "attributes")


def _draw_entry(g: _Drawing, by_part: dict[str, list[str]]) -> tuple[str, str]:
    """Where a PDF enters its branches: the source itself, or the file router
    when more than one kind of file is divided."""
    entry, port = "source", "out"
    if len(by_part) > 1:
        rules = [{"id": _port_for(media), "field": "content_type", "op": "==",
                  "value": media}
                 for part_type in sorted(by_part)
                 for media in sorted(by_part[part_type])]
        entry = g.node("kind", "route.file", {"rules": rules}, "Dateiart")
        g.edge("source", entry)
        port = _port_for(PDF)
    return entry, port


def _draw_page_reading(g: _Drawing, entry: str, port: str, divider: str,
                       ocr_model: str) -> None:
    """Pages, the router, the two OCR readers and the composed page text."""
    g.node("divide_page", divider, label="Seiten")
    g.edge(entry, "divide_page", port)
    g.node("pages_page", "pdf:layout_route", label="Textebene brauchbar?")
    g.edge("divide_page", "pages_page")
    if "empty" in node_types.get(divider).outputs:
        g.edge("divide_page", "pages_page", "empty")
    # Tesseract reads what the router could not trust — a scan, a scanned
    # annex, a broken encoding — at every level: this is the only text such a
    # page will ever have at `minimal`, and a project analysed there must still
    # find its scans by their words. No model: the lowest level promises
    # none. What Tesseract read weakly or not at all PaddleOCR-VL reads
    # again from `standard` up, and its edge ranks first where it runs.
    g.node("ocr_text", "pdf:blocks_ocr", {}, "Scan-Seiten lesen (Tesseract)",
           aspects=ALL_TIERS)
    g.edge("pages_page", "ocr_text", "vlm")
    g.node("ocr_page", "pdf:blocks_vlm", {"model": ocr_model, "engine": "full"},
           "Schwache Scan-Seiten lesen (PaddleOCR-VL)", aspects=VECTOR_TIERS)
    for weak in ("weak", "empty"):
        g.edge("ocr_text", "ocr_page", weak)
    g.node("compose_page", "text.compose", label="Seitentext")
    g.edge("pages_page", "compose_page", "native", into=node_types.P_TEXT)
    for read in ("out", "weak"):
        g.edge("ocr_text", "compose_page", read, into=node_types.P_TEXT)
    g.edge("ocr_page", "compose_page", into=node_types.P_TEXT, precedence=1)


def _draw_page_projection(g: _Drawing, embed_model: str) -> None:
    # Pages: published, not embedded. The passages carry the vectors; the page
    # carries the full text, the keyword index and `read_page`. The model is
    # named all the same: a data state reads its query-embedding model off the
    # first projection it finds, and a text-only one must not answer with the
    # catalogue default.
    g.node("project_page", "store.item", {"embed": False, "model": embed_model},
           "Seiten veröffentlichen", aspects=ALL_TIERS)
    g.edge("compose_page", "project_page", into=node_types.P_TEXT)
    g.node("chunk_page", "text.chunk", label="Passagen schneiden",
           aspects=VECTOR_TIERS)
    g.edge("compose_page", "chunk_page", into=node_types.P_TEXT)
    g.node("project_passage", "store.item",
           {"embed": True, "model": embed_model}, "Passagen einbetten",
           aspects={"text": VECTOR_TIERS, "vector": VECTOR_TIERS})
    g.edge("chunk_page", "project_passage", into=node_types.P_TEXT)


def _draw_metadata(g: _Drawing, entry: str, port: str, meta_model: str) -> None:
    """Metadata, as in the Standard pipeline."""
    g.node("meta_page", "llm.extract",
           {"model": meta_model, "ask": [dict(f) for f in _SEED_ASK]},
           "Metadaten extrahieren")
    g.edge(entry, "meta_page", port)
    g.edge("compose_page", "meta_page", into=node_types.P_TEXT)
    g.node("derive", "attr.derive",
           {"derivations": [dict(r) for r in _SEED_DERIVATIONS]},
           "Jahr ableiten")
    g.edge("meta_page", "derive")
    g.edge("derive", "attributes")


def _draw_searchable_copy(g: _Drawing, entry: str, port: str) -> None:
    # For the READER, and where Tesseract's page reading is taken from: the
    # yellow highlighting of a hit needs a text layer under the pixels, and
    # Tesseract writes one, on the CPU, once per scanned report — at every
    # level, because the reading is.
    g.node("route_pdf", "pdf:route", label="Textebene oder Scan?")
    g.edge(entry, "route_pdf", port)
    g.node("ocr_pdf", "pdf:searchable", label="Durchsuchbare Fassung (OCR)",
           aspects=ALL_TIERS)
    g.edge("route_pdf", "ocr_pdf", "scan")


def _draw_figures(g: _Drawing, caption_model: str, embed_model: str) -> None:
    """Figures: findable by words, nothing more."""
    g.node("gate_figure", "pdf:gate", label="Grafik auf der Seite?")
    g.edge("divide_page", "gate_figure")
    g.node("detect_figure", "pdf:figures", label="Abbildungen ausschneiden")
    g.edge("gate_figure", "detect_figure", "has_graphics")
    g.node("caption_figure", "vision.describe",
           {"model": caption_model, "prompt": CAPTION_PROMPT,
            "max_tokens": CAPTION_MAX_TOKENS},
           "Bildunterschrift (kleines Sehmodell)", aspects=VECTOR_TIERS)
    g.edge("detect_figure", "caption_figure")
    g.edge("compose_page", "caption_figure", into=node_types.P_TEXT)
    g.node("project_figure", "store.item", {"embed": True, "model": embed_model},
           "Abbildungen veröffentlichen",
           aspects={"text": VECTOR_TIERS, "vector": VECTOR_TIERS})
    g.edge("caption_figure", "project_figure", into=node_types.P_TEXT)


def _draw_pictures(g: _Drawing, entry: str, by_part: dict[str, list[str]],
                   pdf_part: str, caption_model: str, embed_model: str) -> None:
    """Pictures that ARE their file (image plugin): one captioned branch per
    described part type."""
    row = 0
    for part_type in sorted(by_part):
        if part_type == pdf_part or not content.is_described(part_type):
            continue
        maker = contract.produces(part_type)
        if not maker:
            continue
        slug = part_type.rsplit("/", 1)[-1]
        branch = _port_for(by_part[part_type][0])
        g.node(f"divide_{slug}", maker, label="Bilder", row=row)
        g.edge(entry, f"divide_{slug}", branch)
        g.node(f"caption_{slug}", "vision.describe",
               {"model": caption_model, "prompt": CAPTION_PROMPT,
                "max_tokens": CAPTION_MAX_TOKENS},
               "Bildunterschrift (kleines Sehmodell)", aspects=VECTOR_TIERS,
               row=row)
        g.edge(f"divide_{slug}", f"caption_{slug}")
        g.node(f"project_{slug}", "store.item",
               {"embed": True, "model": embed_model}, "Bilder veröffentlichen",
               aspects={"text": VECTOR_TIERS, "vector": VECTOR_TIERS}, row=row)
        g.edge(f"caption_{slug}", f"project_{slug}", into=node_types.P_TEXT)
        row += 1


def build(embed_model: str = EMBED_MODEL, caption_model: str = CAPTION_MODEL,
          meta_model: str = META_MODEL, ocr_model: str = OCR_MODEL,
          ) -> tuple[list[dict], list[dict]]:
    """The graph, as node and edge dicts. Needs the plugins loaded: the
    divider, the router, the OCR and the figure steps are the PDF plugin's,
    and the picture branch exists only where a plugin contributes a picture
    type (`plugins.subdivided_types`)."""
    g = _Drawing()
    pdf_part, divider = _pdf_divider()
    by_part = _parts_by_type()
    _draw_attributes(g)
    entry, port = _draw_entry(g, by_part)
    _draw_page_reading(g, entry, port, divider, ocr_model)
    _draw_page_projection(g, embed_model)
    _draw_metadata(g, entry, port, meta_model)
    _draw_searchable_copy(g, entry, port)
    _draw_figures(g, caption_model, embed_model)
    _draw_pictures(g, entry, by_part, pdf_part, caption_model, embed_model)
    return g.nodes, g.edges


# --- The document -------------------------------------------------------------

PROSE = """## Das Verfahren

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
"""


PROSE_EN = """## The method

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
"""


def document(pipeline: dict, lang: str = "de") -> str:
    """The pipeline document: the generated export with this method's prose
    in front of the import notes. One source for both halves. Published
    without the export time: the page changes when the method does. `lang`
    is the language of the prose (`de` for `docs/de/`, `en` for the English
    root); the graph block is the same in both."""
    import export_pipeline

    prose = PROSE_EN if lang == "en" else PROSE
    summary = DESCRIPTION_EN if lang == "en" else None
    text = export_pipeline.to_markdown({**pipeline, "updated_at": None},
                                       lang, summary)
    head, sep, tail = text.partition("\n## Import\n")
    if not sep:
        return text + "\n" + prose
    return head + "\n" + prose.rstrip() + "\n" + sep + tail


# --- CLI ---------------------------------------------------------------------

def _wire_host() -> None:
    """Tell the engine about this deployment, the way the server's lifespan
    does — a script has to do it itself (`clone_pipeline_models._wire_host`).

    Without plugins configured (a laptop, a scratch database) the two
    first-party manifests shipped with this repository are enabled instead:
    a graph needs their DECLARATIONS to validate and to be stored, and running
    the steps is the server's business, where `MPA_PLUGINS` names the
    services."""
    from backend.cli import _load_dotenv
    from backend.services import corpus

    _load_dotenv()
    corpus.configure()
    states = corpus.load_plugins()
    if states:
        off = [pid for pid, state in sorted(states.items())
               if state != "enabled"]
        if off:
            print(f"warning: plugins not enabled: {', '.join(off)}",
                  file=sys.stderr)
        return
    from mpa_image_plugin import plugin as image_plugin
    from mpa_pdf_plugin import plugin as pdf_plugin

    for plugin in (pdf_plugin, image_plugin):
        contract.enable(contract.parse(plugin.manifest()))
    print("note: no plugins configured (MPA_PLUGINS) — validated against "
          "the first-party manifests shipped with this repository",
          file=sys.stderr)


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", default=NAME)
    ap.add_argument("--embed", default=EMBED_MODEL,
                    help="embedding model of passages, captions and queries")
    ap.add_argument("--reranker", default=RERANKER_MODEL,
                    help="cross-encoder behind the RRF fusion; empty = none")
    ap.add_argument("--rerank-candidates", type=int,
                    default=RERANK_CANDIDATES)
    ap.add_argument("--caption-model", default=CAPTION_MODEL,
                    help="the small vision model that captions a figure")
    ap.add_argument("--meta-model", default=META_MODEL)
    ap.add_argument("--ocr-model", default=OCR_MODEL,
                    help="reads the pages the router sends to `vlm`")
    ap.add_argument("--start", action="store_true",
                    help="snapshot the pipeline as a run and set it computing")
    ap.add_argument("--activate", action="store_true",
                    help="adopt that run as the data state (implies --start)")
    ap.add_argument("--export", metavar="FILE",
                    help="write the pipeline document here")
    ap.add_argument("--lang", choices=("de", "en"), default="de",
                    help="language of the document's prose (de: docs/de/, "
                         "en: the English docs root)")
    return ap


def _create_or_update(conn, name: str, nodes: list[dict], edges: list[dict],
                      params: dict | None) -> dict:
    """The pipeline under `name`, created, or its draft and its retrieval
    replaced where it exists."""
    existing = conn.execute("SELECT id FROM pipelines WHERE name = ?",
                            (name,)).fetchone()
    if existing:
        pipeline = pipelines.save_graph(conn, existing["id"], nodes, edges)
        pipeline = pipelines.update_meta(
            conn, existing["id"],
            {"description": DESCRIPTION, "retrieval": "hybrid",
             "retrieval_params": params})
        print(f"pipeline {name!r} updated (id {pipeline['id']})")
    else:
        pipeline = pipelines.create(conn, name, nodes, edges,
                                    "hybrid", DESCRIPTION,
                                    retrieval_params=params)
        print(f"pipeline {name!r} created (id {pipeline['id']})")
    return pipeline


def _print_pending(conn, pipeline: dict) -> None:
    from mpa_corpus import work
    print("\nstep                 pending")
    for n in sorted(pipeline["nodes"], key=lambda n: n["node_id"]):
        try:
            p = work.progress(conn, pipeline, n)
            print(f"{n['node_id']:<20} {p['pending']}")
        except Exception as exc:      # noqa: BLE001 — one row per step
            print(f"{n['node_id']:<20} ? ({exc})")


def _start(conn, pipeline: dict, activate: bool) -> None:
    run = runs_data.start(conn, pipeline)
    print(f"started run #{run['id']} (graph {run.get('graph_key')})")
    if activate:
        runs_data.activate(conn, int(run["id"]))
        print(f"adopted run #{run['id']} as the data state")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)

    _wire_host()
    conn = connect()
    try:
        nodes, edges = build(args.embed, args.caption_model, args.meta_model,
                             args.ocr_model)
        problems = pipelines.validate(nodes, edges)
        if problems:
            print("graph is not valid:")
            for p in problems:
                print(" -", p)
            return 1
        for w in pipelines.warnings(nodes, edges):
            print(f"warning: {w['node_id']}: {w['code']} {w.get('detail')}")

        params = retrieval_params(args.reranker, args.rerank_candidates)
        pipeline = _create_or_update(conn, args.name, nodes, edges, params)
        _print_pending(conn, pipeline)

        if args.export:
            Path(args.export).write_text(document(pipeline, args.lang),
                                         encoding="utf-8")
            print(f"\ndocument -> {args.export}")

        if args.start or args.activate:
            _start(conn, pipeline, args.activate)
        else:
            print("\nnot started — pass --start when the graph reads right")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
