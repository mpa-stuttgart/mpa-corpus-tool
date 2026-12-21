#!/usr/bin/env python3
"""Create the "Tiefes multimodales RAG" analysis pipeline.

The expensive one among the retrieval methods the methods report compares
(docs/develop/pipelines/text-rag.md is the textbook one): every page,
every diagram, every table and every photograph is read in depth by the strongest document VLM that fits one A100 80 GB, the reading is
indexed beside the native text, pages and crops carry visual vectors, and a
multimodal reranker sits behind the fusion. The answering model is the same
as in the other methods — what differs is only what the corpus KNOWS.

    report PDF
      -> pdf:route             text layer or scan?        -> pdf:searchable (OCR)
      -> pdf:extract           pages
      -> pdf:layout_route      text layer usable?         -> native | vlm
      -> pdf:blocks            blocks from the text layer
      -> pdf:blocks_ocr        blocks by Tesseract (scan pages, every level)
      -> pdf:blocks_vlm        blocks by PaddleOCR-VL (weak scan pages,
                               from standard up)
      -> text.compose          ONE text version per page (binding)
      -> store.item            pages: text + vector
      -> llm.extract           metadata -> attr.derive -> store.attributes
      -> docgraph.link         the deep VLM links the blocks
      -> docgraph.assemble     evidence units (mpa/evidence)
      -> embed.evidence        evidence vectors
      -> vision.analyze        the deep VLM reads every page as an image
                               -> mpa/analysis, an item OF ITS OWN beside the text
      -> store.item            deep readings: text + vector
      -> embed.visual          page images as vectors
      figure branch: pdf:gate -> pdf:figures -> vision.structure (Paddle)
                     -> vision.describe (deep VLM, deep prompt)
                     -> store.item (text + vector); embed.visual (crops)
      image files (image plugin): image:extract -> vision.describe (deep)
                     -> store.item; embed.visual

The text layer or the OCR IS the page's text, and no model overwrites it.
The deep reading is an item of its own under the page (`mpa/analysis`),
published by a projection of its own, and a hit in it is reported at the
page.

The model services that must exist at the orchestrator (they belong to the
orchestrator): `qwen3.8-27b-fp8`,
`qwen3-vl-reranker-8b`, `qwen3.8-27b-int4` (the chat model),
`qwen3-vl-embedding-8b`, `qwen3-reranker-8b`, `paddleocr-vl`, and the Ollama
tag `qwen3-embedding:8b-fp16` (to pull).

    uv run python tools/seed_deep_multimodal_pipeline.py [--start] [--activate]
        [--export docs/de/develop/pipelines/deep-multimodal.md]
    uv run python tools/seed_deep_multimodal_pipeline.py --offline \\
        --export docs/de/develop/pipelines/deep-multimodal.md    # no running deployment
    uv run python tools/seed_deep_multimodal_pipeline.py --offline --lang en \\
        --export docs/develop/pipelines/deep-multimodal.md       # the English page

`--offline` takes the plugin manifests from the source packages instead of
from running plugin services, so the graph can be validated and the document
written from a checkout; it still needs a database (`MPA_SQLITE_PATH`), and
a throwaway one is enough for the document.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python" / "app"))
sys.path.insert(0, str(ROOT))

from mpa_corpus import content                        # noqa: E402
from mpa_corpus import graph as pipelines             # noqa: E402
from mpa_corpus import nodes as node_types            # noqa: E402
from mpa_corpus import plugins as contract            # noqa: E402
from mpa_corpus import runs as runs_data              # noqa: E402

NAME = "Tiefes multimodales RAG"
DESCRIPTION = (
    "Jede Seite, jedes Diagramm, jede Tabelle und jedes Foto mit dem "
    "stärksten Dokument-Sehmodell auf einer A100 in der Tiefe gelesen: die "
    "Tiefenlesung als eigenes Item neben dem verbindlichen Seitentext, "
    "Belegstellen, Bildvektoren für Seiten und Abbildungen, Cross-Encoder "
    "und multimodaler Reranker hinter der Fusion")
#: The description in English, for the English page only: the stored one is
#: the German above.
DESCRIPTION_EN = (
    "Every page, every diagram, every table and every photograph read in "
    "depth by the strongest document vision model on one A100: the deep "
    "reading as an item of its own beside the binding page text, evidence "
    "units, image vectors for pages and figures, cross-encoder and multimodal "
    "reranker behind the fusion")

# Served model names (--served-model-name of the vLLM services, reachable
# through MPA_OPENAI_COMPAT_MODELS) and one Ollama tag. Chosen from a survey
# of the state of the art, summarised in the pipeline document.
DEEP_MODEL = "qwen3.8-27b-fp8"
META_MODEL = "qwen3.8-27b-int4"
EMBED_MODEL = "qwen3-embedding:8b-fp16"
VISUAL_MODEL = "qwen3-vl-embedding-8b"
STRUCTURE_MODEL = "paddleocr-vl"
RERANKER_MODEL = "qwen3-reranker-8b"
VL_RERANKER_MODEL = "qwen3-vl-reranker-8b"
RERANK_CANDIDATES = 30

#: What the deep VLM is asked about ONE crop — the same spirit as the page
#: prompt (`mpa_corpus.prompts.DEFAULT_ANALYZE_PROMPT`), for a single figure
#: or table. A per-node parameter of this pipeline and not a catalogue
#: default: the catalogue's `vision.describe` prompt is what every other
#: pipeline fingerprints against. Placeholders are the kind's declared ones.
DEEP_FIGURE_PROMPT = (
    "Du siehst eine einzelne {kind_label} aus einem Dokument.{holdings} "
    "Analysiere sie "
    "vollständig und sachlich als Markdown mit diesen Punkten:\n"
    "- **Art**: Diagrammtyp (Linien-, Balken-, Streudiagramm, Messkurve, "
    "Zeitverlauf, Kennlinie …), Foto (Übersicht, Detail, Bruchfläche, "
    "Prüfaufbau), Skizze oder Tabelle.\n"
    "- **Gegenstand**: Bauteil, Probe, Material, Prüfung, Verfahren — nur, "
    "wenn beschriftet oder im Kontext belegt.\n"
    "- **Achsen und Legende** (bei Diagrammen): Größe, Einheit und Wertebereich "
    "je Achse; Kurven und Serien mit ihrem Legendentext.\n"
    "- **Abgelesene Werte**: an beschrifteten oder markierten Punkten, jeder "
    "Wert mit Einheit; der Verlauf in einem Satz; danach die Zeile "
    "„Ablesegenauigkeit: …“.\n"
    "- **Tabellenwerte**: bei einer Tabelle die Zellen exakt wie gedruckt als "
    "Markdown-Tabelle — steht der Zellentext in den Strukturdaten, übernimm ihn "
    "von dort und lies ihn nicht neu ab.\n"
    "- **Befunde** (bei Fotos): Risse, Schäden, Verformungen, Verfärbungen, "
    "Bruchmerkmale, mit ihrer Lage; Maßstab oder Vergrößerung, wenn "
    "angegeben.\n"
    "- **Unsicher**: Unleserliches oder Mehrdeutiges — nie raten, stattdessen "
    "„nicht lesbar“.\n"
    "Nenne die Bild- oder Tabellennummer, wenn sie im Kontext steht. Erfinde "
    "keine Werte, Nummern, Bezeichnungen oder Normen. Gib NUR die Analyse zurück, "
    "keine Einleitung.{context}{structure}"
)
DEEP_FIGURE_MAX_TOKENS = 800

#: The tiers, as the seed graph spells them (`graph.SEED_LEVELS`). A step
#: capped at `full` runs only for files whose scope is the full one; text and
#: OCR run at every level, so a file that asks for less still has a corpus.
ALL = ["minimal", "standard", "full"]
FROM_STANDARD = ["standard", "full"]
FULL = ["full"]

LAYOUT = {
    "source": (0, 420), "kind": (200, 420),
    "name": (200, 40), "register": (440, 40), "derive": (1980, 40),
    "attributes": (2220, 40),
    "route_pdf": (440, 620), "ocr_pdf": (700, 620),
    "divide_page": (440, 420),
    "pages_page": (700, 300), "blocks_native": (960, 200),
    "blocks_ocr": (960, 380), "blocks_vlm": (1220, 500),
    "compose_page": (1220, 300),
    "project_page": (1480, 200), "meta_page": (1720, 40),
    "link_page": (1480, 380), "assemble": (1720, 380),
    "embed_evidence": (1980, 380),
    "analyze_page": (1480, 560), "project_analysis": (1740, 560),
    "embed_page_visual": (700, 780),
    "gate_page": (700, 940), "detect_figure": (960, 940),
    "structure_figure": (1220, 940), "describe_figure": (1480, 940),
    "project_figure": (1740, 940), "embed_figure_visual": (1220, 1120),
    "divide_picture": (440, 1320), "describe_picture": (700, 1320),
    "project_picture": (960, 1320), "embed_picture_visual": (700, 1500),
}


class _Drawing:
    """The graph being drawn: node and edge dicts in the order they are
    added, each node at its place in `LAYOUT`."""

    def __init__(self) -> None:
        self.nodes: list[dict] = []
        self.edges: list[dict] = []

    def node(self, node_id: str, kind: str, params: dict | None = None,
             label: str | None = None, aspects=None) -> str:
        x, y = LAYOUT[node_id]
        self.nodes.append({"node_id": node_id, "kind": kind,
                           "params": params or {}, "pos_x": x, "pos_y": y,
                           "label": label, "aspects": aspects})
        return node_id

    def edge(self, a: str, b: str, port: str = "out", into: str = "in",
             precedence: int = 0) -> None:
        self.edges.append({"from_node": a, "from_port": port, "to_node": b,
                           "to_port": into,
                           **({"precedence": precedence} if precedence else {})})


def _page_divider() -> str:
    """The step that divides a report into pages, once every PDF step this
    graph names is known to be contributed."""
    divider = contract.produces(content.PAGE)
    if not divider:
        raise SystemExit("no plugin divides reports into pages — enable the "
                         "PDF plugin (MPA_PLUGINS) before seeding")
    for kind in ("pdf:route", "pdf:searchable", "pdf:layout_route",
                 "pdf:blocks", "pdf:blocks_ocr", "pdf:blocks_vlm", "pdf:gate",
                 "pdf:figures"):
        if kind not in node_types.NODE_TYPES:
            raise SystemExit(f"the PDF plugin does not contribute {kind!r} — "
                             f"this graph needs it")
    return divider


def _only_looked_at(part_type: str) -> bool:
    maker = contract.produces(part_type)
    return bool(maker) and not any(
        w.what == node_types.W_TEXT for w in node_types.get(maker).writes)


def _picture_branch() -> tuple[str, str]:
    """The divider and the owner of a picture branch, empty where no plugin
    divides image files into a subject.

    The subject is the type that is ONLY looked at: a plugin may also make
    a type that already carries its words (a vector graphic), and the deep
    description belongs behind the one that has none — not behind the first
    in alphabetical order."""
    picture_candidates = [
        t for t in sorted(content.part_types())
        if t != content.PAGE and content.is_described(t) and contract.produces(t)]
    picture_type = next((t for t in picture_candidates if _only_looked_at(t)),
                        picture_candidates[0] if picture_candidates else "")
    picture_divider = contract.produces(picture_type) if picture_type else ""
    picture_owner = (contract.owner_of_type(picture_type)
                     if picture_type else "")
    return picture_divider, picture_owner


def _draw_entry(g: _Drawing, picture_divider: str,
                picture_owner: str) -> tuple[str, str, str]:
    """The source, and the router where there are two kinds of file: the
    node every branch starts at, with the PDF and the picture port."""
    pdf_owner = contract.owner_of_type(content.PAGE) or "pdf"
    g.node("source", "source.documents")
    if not picture_divider:
        return "source", "out", "out"
    # Two kinds of file, so the router that makes the split TRUE: every
    # file-level step is declared over `mpa/file` and would otherwise be
    # handed the whole corpus. Routed on who CLAIMS the file, so a plugin
    # that adds an extension tomorrow routes without an edit here.
    g.node("kind", "route.file", {"rules": [
        {"id": pdf_owner, "field": "plugin", "op": "==",
         "value": pdf_owner},
        {"id": picture_owner, "field": "plugin", "op": "==",
         "value": picture_owner}]}, "Dateiart")
    g.edge("source", "kind")
    return "kind", pdf_owner, picture_owner


def _draw_attributes(g: _Drawing) -> None:
    # What is known about a file: the name, the register, and the projection
    # every filter reads. Wired and empty, as the seed graph wires them — the
    # archive's rules are the deployment's, not this script's.
    g.node("name", "attr.regex")
    g.node("register", "attr.lookup")
    g.node("attributes", "store.attributes",
           {"fields": [dict(f) for f in pipelines._SEED_FIELDS]},
           "Merkmale übernehmen", aspects=list(ALL))
    g.edge("source", "name")
    g.edge("name", "register")
    g.edge("register", "attributes")
    g.edge("name", "attributes")


def _draw_text_spine(g: _Drawing, entry: str, pdf_port: str, divider: str,
                     structure_model: str) -> None:
    """The AUTHORITATIVE text of every page."""
    g.node("divide_page", divider, label="Seiten")
    g.edge(entry, "divide_page", pdf_port)
    # The searchable copy of a scan — a whole-file form a reader opens, made
    # at every level: the deep method must not be the only one that lets a
    # hit in a scan be highlighted.
    g.node("route_pdf", "pdf:route", label="Textebene oder Scan?")
    g.node("ocr_pdf", "pdf:searchable", label="Durchsuchbare Fassung (OCR)",
           aspects=list(ALL))
    g.edge(entry, "route_pdf", pdf_port)
    g.edge("route_pdf", "ocr_pdf", "scan")
    g.node("pages_page", "pdf:layout_route", label="Textebene brauchbar?")
    g.edge("divide_page", "pages_page")
    g.edge("divide_page", "pages_page", "empty")
    g.node("blocks_native", "pdf:blocks", label="Blöcke aus der Textebene")
    # A scan page is read by Tesseract at every level, without a model — the
    # lowest level promises none — and by PaddleOCR-VL again from
    # `standard` up where Tesseract read it weakly or not at all; its edge
    # ranks first where it runs.
    g.node("blocks_ocr", "pdf:blocks_ocr", {},
           "Blöcke per Tesseract (Scan-Seiten)", aspects=list(ALL))
    g.node("blocks_vlm", "pdf:blocks_vlm", {"model": structure_model},
           "Blöcke per PaddleOCR-VL (schwache Scan-Seiten)",
           aspects=list(FROM_STANDARD))
    g.edge("pages_page", "blocks_native", "native")
    g.edge("pages_page", "blocks_ocr", "vlm")
    for weak in ("weak", "empty"):
        g.edge("blocks_ocr", "blocks_vlm", weak)
    g.node("compose_page", "text.compose", label="Textfassung der Seite")
    g.edge("blocks_native", "compose_page", into="text")
    for read in ("out", "weak"):
        g.edge("blocks_ocr", "compose_page", read, into="text")
    g.edge("blocks_vlm", "compose_page", into="text", precedence=1)


def _draw_page_and_metadata(g: _Drawing, entry: str, pdf_port: str,
                            meta_model: str, embed_model: str) -> None:
    # The page: published at every level, embedded from `standard` on — the
    # recall backstop beside the finer channels.
    g.node("project_page", "store.item", {"model": embed_model},
           "Seiten veröffentlichen",
           aspects={"text": list(ALL), "vector": list(FROM_STANDARD)})
    g.edge("compose_page", "project_page", into="text")

    # Metadata out of the report's own words, with the chat model.
    g.node("meta_page", "llm.extract",
           {"model": meta_model, "ask": [dict(a) for a in pipelines._SEED_ASK]},
           "Metadaten")
    g.edge(entry, "meta_page", pdf_port)
    g.edge("compose_page", "meta_page", into="text")
    g.node("derive", "attr.derive",
           {"derivations": [dict(d) for d in pipelines._SEED_DERIVATIONS]})
    g.edge("meta_page", "derive")
    g.edge("derive", "attributes")


def _draw_deep_pages(g: _Drawing, deep_model: str, embed_model: str,
                     visual_model: str) -> None:
    # --- the document graph: the deep VLM links, the engine assembles --------
    g.node("link_page", "docgraph.link", {"model": deep_model},
           "Blöcke semantisch verknüpfen (tiefes VLM)", aspects=list(FULL))
    g.edge("compose_page", "link_page")
    g.node("assemble", "docgraph.assemble", label="Belegstellen")
    g.edge("link_page", "assemble")
    g.node("embed_evidence", "embed.evidence", {"model": embed_model},
           "Belegstellen einbetten", aspects=list(FULL))
    g.edge("assemble", "embed_evidence")

    # --- the deep reading: an item of its own beside the text ----------------
    g.node("analyze_page", "vision.analyze",
           {"model": deep_model, "max_tokens": 1500},
           "Seite tief lesen (tiefes VLM)", aspects=list(FULL))
    g.edge("divide_page", "analyze_page")
    g.edge("compose_page", "analyze_page", into="text")
    g.node("project_analysis", "store.item", {"model": embed_model},
           "Tiefenlesungen veröffentlichen",
           aspects={"text": list(FULL), "vector": list(FULL)})
    g.edge("analyze_page", "project_analysis", into="text")

    # --- pages as pictures ----------------------------------------------------
    g.node("embed_page_visual", "embed.visual", {"model": visual_model},
           "Seitenbilder einbetten", aspects=list(FULL))
    g.edge("divide_page", "embed_page_visual")


def _draw_figures(g: _Drawing, deep_model: str, embed_model: str,
                  visual_model: str, structure_model: str) -> None:
    """The figures: geometry, structure, the deep reading of one crop."""
    g.node("gate_page", "pdf:gate", label="Hat die Seite Grafik?")
    g.node("detect_figure", "pdf:figures", label="Abbildungen und Tabellen")
    g.edge("divide_page", "gate_page")
    g.edge("gate_page", "detect_figure", "has_graphics")
    # The whole figure branch is the deep method's and capped with it: a
    # projection published at `standard` over a reading that only runs at
    # `full` would publish the empty string (`graph.warnings`,
    # `aspect_uncovered`), so the structure read and the projection follow
    # the reading. At `standard` this pipeline is a text pipeline.
    g.node("structure_figure", "vision.structure", {"model": structure_model},
           "Strukturextraktion (PaddleOCR-VL)", aspects=list(FULL))
    g.edge("detect_figure", "structure_figure")
    g.node("describe_figure", "vision.describe",
           {"model": deep_model, "prompt": DEEP_FIGURE_PROMPT,
            "max_tokens": DEEP_FIGURE_MAX_TOKENS},
           "Abbildung tief lesen (tiefes VLM)", aspects=list(FULL))
    g.edge("structure_figure", "describe_figure")
    g.edge("compose_page", "describe_figure", into="text")
    g.node("project_figure", "store.item", {"model": embed_model},
           "Abbildungen veröffentlichen",
           aspects={"text": list(FULL), "vector": list(FULL)})
    g.edge("describe_figure", "project_figure", into="text")
    g.node("embed_figure_visual", "embed.visual", {"model": visual_model},
           "Abbildungen als Bild einbetten", aspects=list(FULL))
    g.edge("detect_figure", "embed_figure_visual")


def _draw_pictures(g: _Drawing, entry: str, picture_port: str,
                   picture_divider: str, deep_model: str, embed_model: str,
                   visual_model: str) -> None:
    """Image files, where a plugin brings them."""
    g.node("divide_picture", picture_divider, label="Bild als Ganzes")
    g.edge(entry, "divide_picture", picture_port)
    g.node("describe_picture", "vision.describe",
           {"model": deep_model, "prompt": DEEP_FIGURE_PROMPT,
            "max_tokens": DEEP_FIGURE_MAX_TOKENS},
           "Bild tief lesen (tiefes VLM)", aspects=list(FULL))
    g.edge("divide_picture", "describe_picture")
    g.node("project_picture", "store.item", {"model": embed_model},
           "Bilder veröffentlichen",
           aspects={"text": list(FULL), "vector": list(FULL)})
    g.edge("describe_picture", "project_picture", into="text")
    g.node("embed_picture_visual", "embed.visual", {"model": visual_model},
           "Bilder als Bild einbetten", aspects=list(FULL))
    g.edge("divide_picture", "embed_picture_visual")


def build(deep_model: str = DEEP_MODEL, meta_model: str = META_MODEL,
          embed_model: str = EMBED_MODEL, visual_model: str = VISUAL_MODEL,
          structure_model: str = STRUCTURE_MODEL,
          ) -> tuple[list[dict], list[dict]]:
    """The graph, drawn against the plugins enabled in this process.

    The PDF branch names the PDF plugin's steps — this is the deep method for
    reports, and a report is a PDF; a picture branch is drawn only where a
    plugin divides image files into a picture the corpus describes (the
    image plugin), because a file-level step is handed every file and a page
    step over a photograph fails one item at a time."""
    g = _Drawing()
    divider = _page_divider()
    picture_divider, picture_owner = _picture_branch()
    entry, pdf_port, picture_port = _draw_entry(g, picture_divider,
                                                picture_owner)
    _draw_attributes(g)
    _draw_text_spine(g, entry, pdf_port, divider, structure_model)
    _draw_page_and_metadata(g, entry, pdf_port, meta_model, embed_model)
    _draw_deep_pages(g, deep_model, embed_model, visual_model)
    _draw_figures(g, deep_model, embed_model, visual_model, structure_model)
    if picture_divider:
        _draw_pictures(g, entry, picture_port, picture_divider, deep_model,
                       embed_model, visual_model)
    return g.nodes, g.edges


def retrieval_params(reranker: str = RERANKER_MODEL,
                     vl_reranker: str = VL_RERANKER_MODEL,
                     candidates: int = RERANK_CANDIDATES) -> dict:
    """What the pipeline row says about question time: hybrid retrieval, the
    fused pool a cross-encoder re-orders, and the multimodal reranker behind
    the picture search."""
    out: dict = {"rerank_candidates": int(candidates)}
    if reranker.strip():
        out["reranker_model"] = reranker.strip()
    if vl_reranker.strip():
        out["vl_reranker_model"] = vl_reranker.strip()
    return out


def create_or_update(conn, name: str, nodes: list[dict], edges: list[dict],
                     params: dict, description: str = DESCRIPTION) -> dict:
    """The pipeline, created — or, under a name that exists, its draft
    replaced. Never started here: saving is not starting."""
    row = conn.execute("SELECT id FROM pipelines WHERE name = ?",
                       (name,)).fetchone()
    if row:
        pipeline = pipelines.save_graph(conn, row["id"], nodes, edges)
        return pipelines.update_meta(conn, row["id"], {
            "description": description, "retrieval": "hybrid",
            "retrieval_params": params})
    return pipelines.create(conn, name, nodes, edges, "hybrid", description,
                            retrieval_params=params)


# --- the document --------------------------------------------------------------

#: An example corpus in round numbers — what every cost line below rests on.
PAGES = 10_000
FIGURES = 12_000
#: Assumed aggregate throughput of the deep VLM under batch load, in output
#: tokens per second. An ASSUMPTION: what was measured is 105 tok/s
#: single-stream for the INT4 variant with MTP on an A100; the batch
#: throughput of the FP8 service is unmeasured until it runs.
ASSUMED_TOK_S = 400
#: Tokens per call, as the nodes are set: the page reading and the crop
#: reading in output tokens, an image in the tool's prompt-fit estimate.
ANALYZE_OUT, FIGURE_OUT, LINK_OUT = 1500, 800, 600
IMAGE_TOKENS = 1600


def _hours(tokens: int, per_s: int = ASSUMED_TOK_S) -> float:
    return tokens / per_s / 3600


def _n(value: int) -> str:
    """A count the way a German text prints it: 10.000."""
    return f"{value:,}".replace(",", ".")


def _m(tokens: int) -> str:
    """Millions of tokens with a decimal comma: 17,1 M."""
    return f"{tokens / 1e6:.1f}".replace(".", ",") + " M"


def _h(tokens: int, per_s: int = ASSUMED_TOK_S) -> str:
    """Hours with a decimal comma: 11,9."""
    return f"{_hours(tokens, per_s):.1f}".replace(".", ",")


def _prose_intro() -> list[str]:
    """The title and the method in one paragraph."""
    return [
        f"# {NAME}", "",
        "Das aufwendige unter den Verfahren, die der Verfahrensbericht "
        "nebeneinanderstellt: dieselbe Suche wie beim [Text-RAG](text-rag) — "
        "Stichwort und Vektor, Fusion, Reranker, Antwortmodell —, aber der "
        "Korpus weiß vorher mehr. Jede Seite, jedes Diagramm, jede Tabelle und "
        "jedes Foto ist mit der vollen Fähigkeit eines großen Sehmodells "
        "gelesen: Achsen, Kurvenwerte, Tabellenzellen, Aufbau, Befunde auf "
        "Fotos. Diese Datei ist **generiert** — aus "
        "`tools/seed_deep_multimodal_pipeline.py`, Prosa und Graph aus "
        "demselben Skript, damit beides nicht auseinanderläuft.", "",
        "## Das Verfahren in einem Absatz", "",
        "Der Seitentext bleibt, was er ist: die Textebene der PDF, bei Scans "
        "die OCR (Tesseract je Block, PaddleOCR-VL für die schwach gelesenen "
        "Seiten, Tesseract auch für die durchsuchbare Kopie). Kein Modell "
        "überschreibt ihn — das gilt in jeder Pipeline und hier erst recht, "
        "weil `1.4301` gegen `1.4310` zwei Stähle sind. Was das Sehmodell "
        "dazu sagt, wird ein **eigenes Item neben dem Text** (`mpa/analysis`, "
        "„Tiefenlesung“): Markdown unter festen Überschriften — Aufbau, "
        "Tabellen, Diagramme mit Ablesegenauigkeit, Fotos, Bezüge, "
        "Unsicher —, gestützt auf den Seitentext als verbindliche Quelle jeder "
        "Zahl. Die Tiefenlesung wird wie eine Seite veröffentlicht und "
        "eingebettet; ein Treffer darin wird an der Seite gemeldet und öffnet "
        "die Seite. Dazu kommen die Belegstellen des Dokumentgraphen (das "
        "tiefe Modell verbindet die Blöcke, die Maschine setzt die Einheiten "
        "zusammen), Bildvektoren für jede Seite und jeden Crop, und je "
        "Abbildung eine tiefe Lesung des Crops nach derselben Regel.", "",
    ]


def _prose_precomputed(models: dict) -> list[str]:
    """What is computed ahead, step by step, with its level."""
    deep, meta, embed = models["deep"], models["meta"], models["embed"]
    visual, structure = models["visual"], models["structure"]
    return [
        "## Was vorab berechnet wird", "",
        "| Was | Knoten | Modell | Umfang (Aspect) |",
        "|---|---|---|---|",
        "| Seiten teilen, Textebene lesen | `pdf:extract`, `pdf:layout_route`, "
        "`pdf:blocks` | — | alle Stufen |",
        "| Scan-Seiten blockweise lesen | `pdf:blocks_ocr` | Tesseract "
        "| alle Stufen |",
        f"| Schwache Scan-Seiten noch einmal lesen | `pdf:blocks_vlm` | "
        f"`{structure}` | standard, full |",
        "| Durchsuchbare Kopie eines Scans | `pdf:route` → `pdf:searchable` "
        "| Tesseract | alle Stufen |",
        f"| Seitentext veröffentlichen, Seitenvektor | `store.item` | "
        f"`{embed}` | Text: alle Stufen; Vektor: standard, full |",
        f"| Metadaten | `llm.extract` → `attr.derive` → `store.attributes` | "
        f"`{meta}` | folgt den Merkmalen (alle Stufen) |",
        f"| Blöcke semantisch verknüpfen | `docgraph.link` | `{deep}` "
        "(sieht das Seitenbild) | full |",
        f"| Belegstellen zusammensetzen und einbetten | `docgraph.assemble`, "
        f"`embed.evidence` | `{embed}` | full |",
        f"| **Seite tief lesen** | `vision.analyze` → `store.item` | `{deep}`, "
        f"Vektor `{embed}` | full |",
        f"| Seitenbild einbetten | `embed.visual` | `{visual}` | full |",
        "| Abbildungen und Tabellen finden | `pdf:gate` → `pdf:figures` | — "
        "| folgt den Abnehmern |",
        f"| Struktur einer Abbildung (Achsen, Zellen) | `vision.structure` | "
        f"`{structure}` | full |",
        f"| **Abbildung tief lesen** | `vision.describe` (eigener Prompt, "
        f"800 Token) → `store.item` | `{deep}`, Vektor `{embed}` | full |",
        f"| Abbildung als Bild einbetten | `embed.visual` | `{visual}` | full |",
        f"| Bilddateien (Image-Plugin) | `image:extract` → `vision.describe` → "
        f"`store.item`, `embed.visual` | `{deep}`, `{embed}`, `{visual}` | full |",
        "",
        "Ein Vorhaben auf Stufe `full` (oder `*`) bekommt alles; auf `standard` "
        "läuft die Pipeline als Text-RAG (Seitentext, Seitenvektor, Metadaten, "
        "durchsuchbare Kopie, PaddleOCR-VL für schwache Scan-Seiten), "
        "Abbildungen und Tiefenlesungen gibt es dann nicht; auf `minimal` als "
        "reiner Text mit Metadaten, ohne jedes Modell, das ein Bild ansieht. "
        "Die tiefen Schritte sind gedeckelt, damit ein Bericht, für den "
        "niemand die teure Lesung bestellt hat, sie nicht bekommt — und damit "
        "ein Vergleich der Verfahren auf einem Vorhaben mit `full` läuft.", "",
    ]


def _prose_query_time(models: dict) -> list[str]:
    """What happens when a question is asked."""
    reranker, vl_reranker = models["reranker"], models["vl_reranker"]
    return [
        "## Zur Fragezeit", "",
        "Suchmodus `hybrid`: die tolerante Stichwortsuche über den Seitentext, "
        "ein Stichwort-Arm je Tiefenlesungstyp (der Treffer wird an der Seite "
        "gemeldet), ein Vektor-Arm je Kanal — Seiten, Tiefenlesungen, "
        "Belegstellen —, dazu die Bildvektoren der Seiten; alles über RRF auf "
        "die Adresse der Seite fusioniert. Hinter der Fusion ordnet der "
        f"Cross-Encoder `{reranker}` die {RERANK_CANDIDATES} besten Kandidaten "
        "neu; er liest bei einem Treffer aus einer Tiefenlesung zuerst die "
        "Wörter, die getroffen haben, dann den Seitenanfang. Die "
        f"Abbildungssuche fusioniert Stichwort, Text- und Bildvektor je Crop "
        f"und ordnet mit dem multimodalen Reranker `{vl_reranker}` neu, der "
        "den Crop selbst sieht (gezeichnet durch das PDF-Plugin, "
        "`visuals.png`). Das Antwortmodell gehört nicht zur Pipeline: es wird "
        "für die Recherche gewählt und ist für alle Verfahren dasselbe.", "",
    ]


def _prose_models(models: dict) -> list[str]:
    """Which model plays which role, and on which service."""
    deep, meta, embed = models["deep"], models["meta"], models["embed"]
    visual, structure = models["visual"], models["structure"]
    reranker, vl_reranker = models["reranker"], models["vl_reranker"]
    return [
        "## Modelle und Dienste", "",
        "Die Namen im Werkzeug bildet `MPA_OPENAI_COMPAT_MODELS` auf die "
        "Modelldienste ab; die Dienstnamen in der Tabelle sind Beispiele einer "
        "Bereitstellung.", "",
        "| Rolle | Name im Werkzeug | Dienst (Beispiel) |",
        "|---|---|---|",
        f"| tiefes Dokument-Sehmodell | `{deep}` | vLLM `qwen38-vision-server` "
        "(Qwen/Qwen3.8-27B-FP8, Apache 2.0) |",
        f"| multimodaler Reranker | `{vl_reranker}` | vLLM Pooling-Runner "
        "`qwen3-vl-reranker-server` (Qwen/Qwen3-VL-Reranker-8B, "
        "Apache 2.0) |",
        f"| Text-Reranker | `{reranker}` | vLLM `qwen3-reranker-server` |",
        f"| Bild-Embedding | `{visual}` | vLLM `qwen3-vl-embed-server` "
        "(Ein-Vektor-Modell, passt zu `item_visual_vectors`) |",
        f"| Text-Embedding | `{embed}` | Ollama-Tag oder ein abgebildeter "
        "vLLM-Dienst |",
        f"| Metadaten | `{meta}` | vLLM `qwen38-chat-server` (das "
        "Chat-Modell) |",
        f"| Block-OCR, Strukturextraktion | `{structure}` | vLLM "
        "`paddleocr-vl-server` + Parser |",
        "",
        "Warum Qwen3.8-27B in FP8 und kein „40+ B“-Modell: eine Durchsicht des "
        "Stands der Technik zeigte, dass die aktuelle Modellgeneration die "
        "Größenmarke überholt hat — Qwen3.5-27B schlägt Qwen3-VL-235B auf "
        "jeder Dokumentspalte, und Qwen3.8-27B ist mit OmniDocBench 1.5 = 91,1 "
        "und CharXiv-RQ = 83,7 das stärkste offene Modell, das auf eine A100 "
        "80 GB passt; FP8 lädt auf der A100 als W8A16 (nahezu verlustfrei). "
        "Das einzige ≥ 40-B-Modell auf einer Karte (Qwen3.5-122B-A10B, "
        "GPTQ-Int4) ist auf Dokumenten schwächer und lässt für ganzseitige "
        f"Bilder zu wenig KV-Platz. Der Chat bleibt auf `{meta}`, die "
        "Tiefenlesung bekommt ihren eigenen Dienst auf eigener Karte, damit "
        "sich beide nicht die Karte streitig machen.", "",
    ]


def _prose_cost(models: dict) -> list[str]:
    """What the deep readings cost on the example corpus."""
    embed, visual = models["embed"], models["visual"]
    analyze_out = PAGES * ANALYZE_OUT
    figure_out = FIGURES * FIGURE_OUT
    link_out = PAGES * LINK_OUT
    analyze_in = PAGES * (IMAGE_TOKENS + 1500 + 700)
    figure_in = FIGURES * (IMAGE_TOKENS + 800 + 400)
    link_in = PAGES * (IMAGE_TOKENS + 1500 + 500)
    total_out = analyze_out + figure_out + link_out
    total_in = analyze_in + figure_in + link_in
    return [
        "## Was das kostet", "",
        f"Beispielkorpus: rund {_n(PAGES)} Seiten und rund {_n(FIGURES)} "
        "erkannte Abbildungen und Tabellen. Je Aufruf ein Bild (~"
        f"{_n(IMAGE_TOKENS)} Token in der Prompt-Schätzung des Werkzeugs) "
        "plus Seitentext und Anweisung im Prompt; die Ausgabe ist begrenzt "
        "(`max_tokens`).", "",
        "| Schritt | Aufrufe | Ausgabe-Token | Prompt-Token (ca.) | Stunden "
        f"bei {ASSUMED_TOK_S} tok/s Ausgabe |",
        "|---|---|---|---|---|",
        f"| `vision.analyze` (Seiten) | {_n(PAGES)} | {_m(analyze_out)} | "
        f"{_m(analyze_in)} | {_h(analyze_out)} |",
        f"| `vision.describe` (Crops) | {_n(FIGURES)} | {_m(figure_out)} | "
        f"{_m(figure_in)} | {_h(figure_out)} |",
        f"| `docgraph.link` (Seiten) | {_n(PAGES)} | {_m(link_out)} | "
        f"{_m(link_in)} | {_h(link_out)} |",
        f"| **Summe tiefes VLM** | | **{_m(total_out)}** | **{_m(total_in)}** "
        f"| **{_hours(total_out):.0f}** |",
        "",
        f"Die {ASSUMED_TOK_S} tok/s sind eine **Annahme** über den Durchsatz "
        "des FP8-Dienstes unter Batch-Last (`--max-num-seqs 8`); gemessen ist "
        "nur der Einzelstrom der INT4-Variante mit MTP (105 tok/s). "
        "Bei 105 tok/s Einzelstrom wären es rund "
        f"{_hours(total_out, 105):.0f} Stunden, dazu das Prefill der Bilder "
        "(der Bildencoder ist der teurere Teil eines Seitenaufrufs und in der "
        "Tabelle nicht enthalten). Die Einbettungen "
        f"(`{embed}` über Seiten, Tiefenlesungen, Belegstellen und Crops; "
        f"`{visual}` über {_n(PAGES + FIGURES)} Bilder, je Bild ein Aufruf) "
        "kosten daneben Stunden, keine Tage.", "",
    ]


def _prose_omitted(models: dict) -> list[str]:
    """What was left out on purpose, and how to make the pipeline."""
    embed = models["embed"]
    return [
        "## Bewusst weggelassen", "",
        "- Eine Prüfkaskade (`llm.classify`, `llm.review`, `llm.crosscheck`, "
        "`human.review`): sie ist Qualitätskontrolle der Beschreibung, kein "
        "Teil des Retrievals, und sie würde die Verfahren um eine Variable "
        "unterscheiden, die nichts mit „tief lesen“ zu tun hat.",
        "- Multi-Vektor-Retriever (Late Interaction: VultronRetrieverPrime, "
        "ViDoRe v3 Platz 1): brauchen einen anderen Index als "
        "`item_visual_vectors` (ein Vektor je Item) und sind hier außer "
        "Reichweite; `qwen3-vl-embedding-8b` ist das stärkste verfügbare "
        "Ein-Vektor-Modell.",
        "- Ein Neuschreiben des Seitentexts durch das Sehmodell: ein Modell, "
        "das ganze Seiten neu schreibt, kann Ziffern unbemerkt verändern; der "
        "Seitentext bleibt deshalb die Textebene oder die OCR.", "",
        "## Erzeugen und importieren", "",
        "```bash",
        "uv run python tools/seed_deep_multimodal_pipeline.py --start --activate \\",
        "    --export docs/de/develop/pipelines/deep-multimodal.md",
        "# ohne laufende Bereitstellung, nur Graph und Dokument:",
        "uv run python tools/seed_deep_multimodal_pipeline.py --offline \\",
        "    --export docs/de/develop/pipelines/deep-multimodal.md",
        "```", "",
        "Voraussetzungen: die Modelldienste laufen und stehen in "
        f"`MPA_OPENAI_COMPAT_MODELS`, `{embed}` ist verfügbar. Der JSON-Block "
        "am Ende lässt sich auch mit `tools/export_pipeline.py --import` "
        "einlesen; die Fingerabdrücke werden dabei gegen die mitgelieferten "
        "geprüft. Was unten folgt, ist der Export des Index in der Form "
        "`mpa.pipeline/1`.", "",
        "---", "",
    ]


# --- the document, in English -------------------------------------------------
#
# The same sections as above, for the English docs root. Numbers are printed
# the English way (10,000; 17.1 M; 11.9); the facts are the same constants.

def _n_en(value: int) -> str:
    """A count the way an English text prints it: 10,000."""
    return f"{value:,}"


def _m_en(tokens: int) -> str:
    """Millions of tokens with a decimal point: 17.1 M."""
    return f"{tokens / 1e6:.1f} M"


def _h_en(tokens: int, per_s: int = ASSUMED_TOK_S) -> str:
    """Hours with a decimal point: 11.9."""
    return f"{_hours(tokens, per_s):.1f}"


def _prose_intro_en() -> list[str]:
    """The title and the method in one paragraph."""
    return [
        "# Deep multimodal RAG", "",
        "The expensive one among the methods the methods report sets side by "
        "side: the same search as in [text RAG](text-rag) — keyword and "
        "vector, fusion, reranker, answering model —, but the corpus knows "
        "more beforehand. Every page, every diagram, every table and every "
        "photograph has been read with the full capability of a large vision "
        "model: axes, curve values, table cells, structure, findings on "
        "photos. The pipeline is stored under the name "
        f"\"{NAME}\". This file is **generated** — from "
        "`tools/seed_deep_multimodal_pipeline.py`, prose and graph from the "
        "same script, so that the two cannot drift apart.", "",
        "## The method in one paragraph", "",
        "The page text stays what it is: the PDF's text layer, for scans the "
        "OCR (Tesseract per block, PaddleOCR-VL for the weakly read pages, "
        "Tesseract also for the searchable copy). No model overwrites it — "
        "that holds in every pipeline and here all the more, because `1.4301` "
        "and `1.4310` are two different steels. What the vision model says "
        "about the page becomes **an item of its own beside the text** "
        "(`mpa/analysis`, the \"deep reading\"): Markdown under fixed headings "
        "— structure, tables, diagrams with reading accuracy, photos, "
        "references, uncertain —, grounded in the page text as the binding "
        "source of every number. The deep reading is published and embedded "
        "like a page; a hit in it is reported at the page and opens the page. "
        "On top come the evidence units of the document graph (the deep model "
        "links the blocks, the machine assembles the units), image vectors for "
        "every page and every crop, and per figure a deep reading of the crop "
        "under the same rule.", "",
    ]


def _prose_precomputed_en(models: dict) -> list[str]:
    """What is computed ahead, step by step, with its level."""
    deep, meta, embed = models["deep"], models["meta"], models["embed"]
    visual, structure = models["visual"], models["structure"]
    return [
        "## What is computed ahead", "",
        "| What | Nodes | Model | Scope (aspect) |",
        "|---|---|---|---|",
        "| Divide into pages, read the text layer | `pdf:extract`, "
        "`pdf:layout_route`, `pdf:blocks` | — | all levels |",
        "| Read scan pages block by block | `pdf:blocks_ocr` | Tesseract "
        "| all levels |",
        f"| Read weak scan pages once more | `pdf:blocks_vlm` | "
        f"`{structure}` | standard, full |",
        "| Searchable copy of a scan | `pdf:route` → `pdf:searchable` "
        "| Tesseract | all levels |",
        f"| Publish the page text, page vector | `store.item` | "
        f"`{embed}` | text: all levels; vector: standard, full |",
        f"| Metadata | `llm.extract` → `attr.derive` → `store.attributes` | "
        f"`{meta}` | follows the attributes (all levels) |",
        f"| Link blocks semantically | `docgraph.link` | `{deep}` "
        "(sees the page image) | full |",
        f"| Assemble and embed evidence units | `docgraph.assemble`, "
        f"`embed.evidence` | `{embed}` | full |",
        f"| **Read the page in depth** | `vision.analyze` → `store.item` | "
        f"`{deep}`, vector `{embed}` | full |",
        f"| Embed the page image | `embed.visual` | `{visual}` | full |",
        "| Find figures and tables | `pdf:gate` → `pdf:figures` | — "
        "| follows its consumers |",
        f"| Structure of a figure (axes, cells) | `vision.structure` | "
        f"`{structure}` | full |",
        f"| **Read the figure in depth** | `vision.describe` (own prompt, "
        f"800 tokens) → `store.item` | `{deep}`, vector `{embed}` | full |",
        f"| Embed the figure as an image | `embed.visual` | `{visual}` | full |",
        f"| Image files (image plugin) | `image:extract` → `vision.describe` → "
        f"`store.item`, `embed.visual` | `{deep}`, `{embed}`, `{visual}` | full |",
        "",
        "A project at level `full` (or `*`) gets everything; at `standard` the "
        "pipeline runs as text RAG (page text, page vector, metadata, "
        "searchable copy, PaddleOCR-VL for weak scan pages), and there are no "
        "figures and no deep readings; at `minimal` as plain text with "
        "metadata, without any model that looks at a picture. The deep steps "
        "are capped so that a report for which nobody ordered the expensive "
        "reading does not get it — and so that a comparison of the methods "
        "runs on a project at `full`.", "",
    ]


def _prose_query_time_en(models: dict) -> list[str]:
    """What happens when a question is asked."""
    reranker, vl_reranker = models["reranker"], models["vl_reranker"]
    return [
        "## At question time", "",
        "Retrieval mode `hybrid`: the tolerant keyword search over the page "
        "text, one keyword arm per deep-reading type (the hit is reported at "
        "the page), one vector arm per channel — pages, deep readings, "
        "evidence units —, plus the image vectors of the pages; all fused by "
        "RRF onto the address of the page. Behind the fusion the "
        f"cross-encoder `{reranker}` reorders the {RERANK_CANDIDATES} best "
        "candidates; for a hit from a deep reading it reads the words that "
        "matched first, then the start of the page. The figure search fuses "
        "keyword, text vector and image vector per crop and reorders with the "
        f"multimodal reranker `{vl_reranker}`, which sees the crop itself "
        "(drawn by the PDF plugin, `visuals.png`). The answering model is not "
        "part of the pipeline: it is chosen for the research and is the same "
        "for every method.", "",
    ]


def _prose_models_en(models: dict) -> list[str]:
    """Which model plays which role, and on which service."""
    deep, meta, embed = models["deep"], models["meta"], models["embed"]
    visual, structure = models["visual"], models["structure"]
    reranker, vl_reranker = models["reranker"], models["vl_reranker"]
    return [
        "## Models and services", "",
        "`MPA_OPENAI_COMPAT_MODELS` maps the names in the tool onto the model "
        "services; the service names in the table are examples from one "
        "deployment.", "",
        "| Role | Name in the tool | Service (example) |",
        "|---|---|---|",
        f"| deep document vision model | `{deep}` | vLLM "
        "`qwen38-vision-server` (Qwen/Qwen3.8-27B-FP8, Apache 2.0) |",
        f"| multimodal reranker | `{vl_reranker}` | vLLM pooling runner "
        "`qwen3-vl-reranker-server` (Qwen/Qwen3-VL-Reranker-8B, "
        "Apache 2.0) |",
        f"| text reranker | `{reranker}` | vLLM `qwen3-reranker-server` |",
        f"| image embedding | `{visual}` | vLLM `qwen3-vl-embed-server` "
        "(single-vector model, fits `item_visual_vectors`) |",
        f"| text embedding | `{embed}` | Ollama tag or a mapped vLLM "
        "service |",
        f"| metadata | `{meta}` | vLLM `qwen38-chat-server` (the chat "
        "model) |",
        f"| block OCR, structure extraction | `{structure}` | vLLM "
        "`paddleocr-vl-server` + parser |",
        "",
        "Why Qwen3.8-27B in FP8 and not a \"40+ B\" model: a survey of the "
        "state of the art showed that the current model generation has "
        "overtaken the size mark — Qwen3.5-27B beats Qwen3-VL-235B on every "
        "document column, and Qwen3.8-27B, with OmniDocBench 1.5 = 91.1 and "
        "CharXiv-RQ = 83.7, is the strongest open model that fits on an A100 "
        "80 GB; FP8 loads on the A100 as W8A16 (nearly lossless). The only "
        "≥ 40 B model on one card (Qwen3.5-122B-A10B, GPTQ-Int4) is weaker on "
        "documents and leaves too little KV space for whole-page images. The "
        f"chat stays on `{meta}`, the deep reading gets its own service on its "
        "own card, so that the two do not compete for the card.", "",
    ]


def _prose_cost_en(models: dict) -> list[str]:
    """What the deep readings cost on the example corpus."""
    embed, visual = models["embed"], models["visual"]
    analyze_out = PAGES * ANALYZE_OUT
    figure_out = FIGURES * FIGURE_OUT
    link_out = PAGES * LINK_OUT
    analyze_in = PAGES * (IMAGE_TOKENS + 1500 + 700)
    figure_in = FIGURES * (IMAGE_TOKENS + 800 + 400)
    link_in = PAGES * (IMAGE_TOKENS + 1500 + 500)
    total_out = analyze_out + figure_out + link_out
    total_in = analyze_in + figure_in + link_in
    return [
        "## What it costs", "",
        f"Example corpus: about {_n_en(PAGES)} pages and about "
        f"{_n_en(FIGURES)} detected figures and tables. Per call one image "
        f"(~{_n_en(IMAGE_TOKENS)} tokens in the tool's prompt estimate) plus "
        "page text and instruction in the prompt; the output is capped "
        "(`max_tokens`).", "",
        "| Step | Calls | Output tokens | Prompt tokens (approx.) | Hours "
        f"at {ASSUMED_TOK_S} tok/s output |",
        "|---|---|---|---|---|",
        f"| `vision.analyze` (pages) | {_n_en(PAGES)} | {_m_en(analyze_out)} | "
        f"{_m_en(analyze_in)} | {_h_en(analyze_out)} |",
        f"| `vision.describe` (crops) | {_n_en(FIGURES)} | "
        f"{_m_en(figure_out)} | {_m_en(figure_in)} | {_h_en(figure_out)} |",
        f"| `docgraph.link` (pages) | {_n_en(PAGES)} | {_m_en(link_out)} | "
        f"{_m_en(link_in)} | {_h_en(link_out)} |",
        f"| **Total deep VLM** | | **{_m_en(total_out)}** | "
        f"**{_m_en(total_in)}** | **{_hours(total_out):.0f}** |",
        "",
        f"The {ASSUMED_TOK_S} tok/s are an **assumption** about the "
        "throughput of the FP8 service under batch load (`--max-num-seqs 8`); "
        "what has been measured is only the single stream of the INT4 variant "
        "with MTP (105 tok/s). At 105 tok/s single-stream it would be about "
        f"{_hours(total_out, 105):.0f} hours, plus the prefill of the images "
        "(the image encoder is the more expensive part of a page call and is "
        "not in the table). The embeddings "
        f"(`{embed}` over pages, deep readings, evidence units and crops; "
        f"`{visual}` over {_n_en(PAGES + FIGURES)} images, one call per "
        "image) cost hours beside that, not days.", "",
    ]


def _prose_omitted_en(models: dict) -> list[str]:
    """What was left out on purpose, and how to make the pipeline."""
    embed = models["embed"]
    return [
        "## Left out on purpose", "",
        "- A review cascade (`llm.classify`, `llm.review`, `llm.crosscheck`, "
        "`human.review`): it is quality control of the description, not part "
        "of the retrieval, and it would make the methods differ in a variable "
        "that has nothing to do with \"reading in depth\".",
        "- Multi-vector retrievers (late interaction: VultronRetrieverPrime, "
        "rank 1 on ViDoRe v3): they need an index other than "
        "`item_visual_vectors` (one vector per item) and are out of reach "
        "here; `qwen3-vl-embedding-8b` is the strongest single-vector model "
        "available.",
        "- Having the vision model rewrite the page text: a model that "
        "rewrites whole pages can change digits unnoticed; the page text "
        "therefore stays the text layer or the OCR.", "",
        "## Creating and importing", "",
        "```bash",
        "uv run python tools/seed_deep_multimodal_pipeline.py --start --activate \\",
        "    --lang en --export docs/develop/pipelines/deep-multimodal.md",
        "# without a running deployment, only graph and document:",
        "uv run python tools/seed_deep_multimodal_pipeline.py --offline \\",
        "    --lang en --export docs/develop/pipelines/deep-multimodal.md",
        "```", "",
        "Prerequisites: the model services run and are listed in "
        f"`MPA_OPENAI_COMPAT_MODELS`, `{embed}` is available. The JSON block "
        "at the end can also be read in with `tools/export_pipeline.py "
        "--import`; the fingerprints are checked against the ones that came "
        "with it. What follows below is the export of the index in the form "
        "`mpa.pipeline/1`.", "",
        "---", "",
    ]


def prose(pipeline: dict, models: dict, lang: str = "de") -> list[str]:
    """The method in words, in front of the generated export."""
    if lang == "en":
        return [*_prose_intro_en(), *_prose_precomputed_en(models),
                *_prose_query_time_en(models), *_prose_models_en(models),
                *_prose_cost_en(models), *_prose_omitted_en(models)]
    return [*_prose_intro(), *_prose_precomputed(models),
            *_prose_query_time(models), *_prose_models(models),
            *_prose_cost(models), *_prose_omitted(models)]


def document(pipeline: dict, models: dict | None = None,
             lang: str = "de") -> str:
    """The pipeline document: the prose above, the generated export below.

    The export's own title is demoted one level, so the page has one title,
    and the export time is left out: the page changes when the method
    does. `lang` is the language of the prose (`de` for `docs/de/`, `en` for
    the English root); the graph block is the same in both."""
    from tools import export_pipeline

    models = models or {"deep": DEEP_MODEL, "meta": META_MODEL,
                        "embed": EMBED_MODEL, "visual": VISUAL_MODEL,
                        "structure": STRUCTURE_MODEL,
                        "reranker": RERANKER_MODEL,
                        "vl_reranker": VL_RERANKER_MODEL}
    export = export_pipeline.to_markdown(
        {**pipeline, "updated_at": None}, lang,
        DESCRIPTION_EN if lang == "en" else None)
    return "\n".join(prose(pipeline, models, lang)) + "\n#" + export


# --- the host -------------------------------------------------------------------

def _wire_host(offline: bool) -> None:
    """Tell the engine about this deployment, the way the server's lifespan
    does — and load the plugins, because this graph names their steps.

    `offline` enables the manifests of the first-party plugins from their
    source packages instead of asking running services: what a checkout can
    do without a deployment, which is validating the graph and writing the
    document. The address list (`MPA_PLUGINS`) is not consulted then."""
    from backend.cli import _load_dotenv
    from backend.services import corpus

    _load_dotenv()
    corpus.configure()
    if offline:
        from mpa_pdf_plugin import plugin as pdf_plugin
        contract.enable(contract.parse(pdf_plugin.manifest()))
        try:
            from mpa_image_plugin import plugin as image_plugin
        except ImportError:
            print("image plugin not importable — no picture branch",
                  file=sys.stderr)
        else:
            contract.enable(contract.parse(image_plugin.manifest()))
        return
    states = corpus.load_plugins()
    off = [pid for pid, state in sorted(states.items()) if state != "enabled"]
    if not states:
        print("no plugins configured (MPA_PLUGINS) — the graph names the "
              "PDF plugin's steps and cannot be validated without it; use "
              "--offline to take the manifests from the source packages",
              file=sys.stderr)
    elif off:
        print(f"warning: plugins not enabled: {', '.join(off)}", file=sys.stderr)


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", default=NAME)
    ap.add_argument("--deep-model", default=DEEP_MODEL,
                    help="the deep document VLM (vLLM served name)")
    ap.add_argument("--meta-model", default=META_MODEL)
    ap.add_argument("--embed-model", default=EMBED_MODEL, help="Ollama tag")
    ap.add_argument("--visual-model", default=VISUAL_MODEL)
    ap.add_argument("--structure-model", default=STRUCTURE_MODEL)
    ap.add_argument("--reranker-model", default=RERANKER_MODEL,
                    help="cross-encoder behind the fusion; empty = none")
    ap.add_argument("--vl-reranker-model", default=VL_RERANKER_MODEL,
                    help="multimodal reranker of the figure search; empty = none")
    ap.add_argument("--rerank-candidates", type=int, default=RERANK_CANDIDATES)
    ap.add_argument("--start", action="store_true",
                    help="snapshot the graph as a run and set it computing")
    ap.add_argument("--activate", action="store_true",
                    help="adopt that run as THE data state (implies --start)")
    ap.add_argument("--export", metavar="FILE",
                    help="write the pipeline document (prose + mpa.pipeline/1)")
    ap.add_argument("--lang", choices=("de", "en"), default="de",
                    help="language of the document's prose (de: docs/de/, "
                         "en: the English docs root)")
    ap.add_argument("--offline", action="store_true",
                    help="plugin manifests from the source packages, no "
                         "running deployment needed")
    ap.add_argument("--dry-run", action="store_true",
                    help="validate and print, write nothing")
    return ap


def _print_shared(conn, pipeline: dict) -> None:
    """Which steps share their results with the primary pipeline (same
    fingerprint, zero recompute) and which start from nothing. On an
    instance where this IS the primary pipeline there is nothing to compare
    against."""
    from mpa_corpus import work

    base = pipelines.active_pipeline_or_none(conn)
    base_keys = ({n["step_key"] for n in base["nodes"]}
                 if base and base["id"] != pipeline["id"] else None)
    print("\nstep                   shared  pending")
    for n in sorted(pipeline["nodes"], key=lambda n: n["node_id"]):
        p = work.progress(conn, pipeline, n)
        mark = ("-" if base_keys is None
                else "yes" if n["step_key"] in base_keys else "NEW")
        print(f"{n['node_id']:<22} {mark:<6} {p['pending']}")


def _start(conn, pipeline: dict, activate: bool) -> None:
    run = runs_data.start(conn, pipeline)
    print(f"\nstarted run #{run['id']} (graph {run.get('graph_key')})")
    if activate:
        runs_data.activate(conn, int(run["id"]))
        print(f"adopted run #{run['id']} as the data state")


def _export(conn, pipeline: dict, args: argparse.Namespace) -> None:
    models = {"deep": args.deep_model, "meta": args.meta_model,
              "embed": args.embed_model, "visual": args.visual_model,
              "structure": args.structure_model,
              "reranker": args.reranker_model,
              "vl_reranker": args.vl_reranker_model}
    text = document(pipelines.get_pipeline(conn, pipeline["id"]), models,
                    args.lang)
    Path(args.export).write_text(text, encoding="utf-8")
    print(f"document -> {args.export} ({len(text)} characters)")


def _write(args: argparse.Namespace, nodes: list[dict], edges: list[dict],
           params: dict) -> None:
    """Save the pipeline, say what it shares, start it, write its document —
    as far as the arguments ask."""
    from backend.data import connect

    conn = connect()
    try:
        pipeline = create_or_update(conn, args.name, nodes, edges, params)
        print(f"pipeline {args.name!r} written (id {pipeline['id']})")
        _print_shared(conn, pipeline)
        if args.start or args.activate:
            _start(conn, pipeline, args.activate)
        else:
            print("\nnot started — pass --start when the graph reads right")
        if args.export:
            _export(conn, pipeline, args)
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)

    _wire_host(args.offline)

    nodes, edges = build(args.deep_model, args.meta_model, args.embed_model,
                         args.visual_model, args.structure_model)
    problems = pipelines.validate(nodes, edges)
    if problems:
        print("graph is not valid:")
        for p in problems:
            print(" -", p)
        return 1
    for w in pipelines.warnings(nodes, edges):
        print(f"warning: {w['node_id']}: {w['code']} {w.get('detail') or ''}")
    params = retrieval_params(args.reranker_model, args.vl_reranker_model,
                              args.rerank_candidates)
    print(f"{len(nodes)} nodes, {len(edges)} edges; retrieval hybrid, "
          f"{params}")
    if args.dry_run:
        print("dry run — nothing written")
        return 0
    _write(args, nodes, edges, params)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
