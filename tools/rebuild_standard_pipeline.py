"""Rebuild the Standard pipeline into one pipeline with four real levels.

    uv run python tools/rebuild_standard_pipeline.py --dry-run        # show the plan
    uv run python tools/rebuild_standard_pipeline.py --save           # replace the draft
    uv run python tools/rebuild_standard_pipeline.py --save --start   # ... and start run N+1
    uv run python tools/rebuild_standard_pipeline.py --save --start --activate
    uv run python tools/rebuild_standard_pipeline.py --save --revise  # into the run "Speichern" targets

2026-10-13: "keine zwei Stände und zwei Läufe mehr, sondern den
jetzigen Standard-Lauf ersetzen" — and the levels minimal / standard / full
must keep meaning something. So this does not seed a second pipeline beside
"Standard": it takes the Standard graph as it stands on the instance, rewires
it in place and leaves it to `--start` to make the next run of the SAME
pipeline. Unchanged nodes keep their fingerprints, so metadata extraction and
the figure descriptions are not computed again; only what is new computes.

What changes, and at which level ("Standard neu", decision log 2026-10-13):

  minimal   the page's text — from its text layer, or for a scan from
            Tesseract (`pdf:blocks_ocr`, no model; read out of the scan's
            searchable copy, which is made at every level for it and for the
            reader); every other text a file carries (sections, sheets,
            slides, drawings, plain text); metadata; keyword search. No
            vector at all.
  minimal-plus
            + the vector of every text minimal publishes, pages included
            (2026-12-19). Nothing else: the vector is an aspect, not in the
            step key, so raising a corpus from minimal to here embeds and
            publishes nothing again.
  standard  + passages (`text.chunk`) embedded beside the page; + the
            figures as before;
            + PaddleOCR-VL blocks (`pdf:blocks_vlm`) for the scanned pages
            Tesseract read weakly or not at all, ranked over Tesseract's
            reading; + a reranker at query time (a pipeline parameter, not a
            node)
  full      + the deep reading of every page (`vision.analyze`, the core of
            "komplex") as an item beside the text, embedded

From standard up, a file that IS a picture without words (a photograph, a
screenshot) is read by looking at it: its description is its text, as the
seed has drawn it since 2026-10-14 ("A picture put into the chat is
seen"). Not at minimal: no step that shows a model an image runs there
(2026-11-03), and the rebuild caps any it finds and refuses a graph that
still has one.

A kind of file a plugin divides today and the graph has no branch for
(the plain-text plugin came on 2026-12-16, after most Standard graphs were
drawn) gets the branch the seed would draw for it, hung off the graph's file
router; the attribute derivation it feeds is keyed anew for it (no model).

Metadata, attributes, figures and pictures keep their nodes and keys. Their
MODELS move, unless told to keep them (2026-10-13: "kein Modell
unnötig zweimal", and the pipeline's speed before everything else): the
figure describer and the deep reader are ONE Qwen3.8-27B-FP8 (`rag-deep`,
shared with a second RAG service), the metadata model is the Qwen3.8-27B-INT4 the chat
runs on, and every projection embeds with the Qwen3-Embedding-8B behind
`rag-text-embed` — all vLLM, nothing on Ollama. A pipeline has one embedding
space, so `--embed` sets every `store.item` node, not only the new ones. A
switched model means its items are computed again; the plan says so.

Read-only without --save. Needs the plugins loaded (the backend does that;
`python/app` is where this runs: `from backend.services.corpus import
load_plugins`). Runs from a file or from stdin inside the backend pod:
`kubectl exec -i deploy/… -c backend -- python - --dry-run < tools/rebuild_standard_pipeline.py`.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

if "__file__" in globals():
    _ROOT = Path(__file__).resolve().parents[1]
    for sub in ("python/app", "python/corpus-pipeline/src"):
        p = str(_ROOT / sub)
        if p not in sys.path:
            sys.path.insert(0, p)

from mpa_corpus import content                         # noqa: E402
from mpa_corpus import graph as pipelines              # noqa: E402
from mpa_corpus import nodes as node_types             # noqa: E402
from mpa_corpus import prompts                         # noqa: E402

NAME = "Standard"
OCR_MODEL = "paddleocr-vl"
#: How `pdf:blocks_vlm` finds the regions of a weak scan: `full` asks the
#: PaddleOCR-VL parser service (`MPA_PADDLE_PARSER_URL`), `tesseract_regions`
#: takes Tesseract's geometry and needs no service beside the model.
OCR_ENGINE = "full"
#: The models the rebuild writes are TAGS wherever a tag may stand
#: (`model_tags.TAGGABLE`: a `model` or a `vision_model` parameter).
#: A tag keeps the step key still while the installation moves the model
#: underneath it, so the metadata and the descriptions are not recomputed
#: for a model swap; pinning a name here threw that away and silently
#: replaced whatever the installation had chosen (2026-12-19).
DEEP_MODEL = "@default-vlm"
DEEP_MAX_TOKENS = 1500
RERANKER_MODEL = "qwen3-reranker-8b"
RERANK_CANDIDATES = 30
#: The served name of the embedding service (MPA_OPENAI_COMPAT_MODELS maps it
#: to its orchestrator service). NOT a tag, and it must not become one: a
#: vector space is one model, and a tag moved underneath it would put two
#: spaces in one index with nothing to say which vector came from which
#: (`mpa_corpus.model_tags`; `graph.validate` refuses a tag on an
#: `embed_model` parameter, and `TAGGABLE` leaves the type out).
EMBED_MODEL = "qwen3-embedding:8b-fp16"
DESCRIBE_MODEL = DEEP_MODEL          # one vision model for every picture
META_MODEL = "@default-llm"
#: The word that leaves a model where the graph has it.
KEEP = "keep"

ALL_TIERS = list(pipelines.TIERS)
#: The tiers that promise no vision model: `minimal`, and `minimal-plus`,
#: which is minimal with its vectors and nothing else.
NO_VISION = [pipelines.TIER_MINIMAL, pipelines.TIER_MINIMAL_PLUS]
#: Where the vector of a text published at minimal is computed.
TEXT_VECTOR_TIERS = [t for t in ALL_TIERS if t != pipelines.TIER_MINIMAL]
VECTOR_TIERS = [pipelines.TIER_STANDARD, pipelines.TIER_FULL]
FULL = [pipelines.TIER_FULL]
ROUTER = "route.file"


class Shape(Exception):
    """The graph is not the Standard shape this rebuild knows."""


def _one(nodes: list[dict], kind: str, what: str) -> dict:
    found = [n for n in nodes if n["kind"] == kind]
    if len(found) != 1:
        raise Shape(f"expected exactly one {kind} ({what}), found {len(found)}")
    return found[0]


def _targets(edges: list[dict], node_id: str, port: str | None = None) -> list[str]:
    return [e["to_node"] for e in edges
            if e["from_node"] == node_id and (port is None or (e.get("from_port") or "out") == port)]


def _keeps(wanted: str | None) -> bool:
    return wanted is None or str(wanted).strip().lower() in ("", KEEP)


class _Rewiring:
    """The graph under rewiring: copies of its nodes and edges, an index by
    id, and the report of every change, one line each."""

    def __init__(self, nodes: list[dict], edges: list[dict]) -> None:
        self.nodes = copy.deepcopy(nodes)
        self.edges = copy.deepcopy(edges)
        self.report: list[str] = []
        self.by_id = {n["node_id"]: n for n in self.nodes}

    def switch(self, kind: str, wanted: str | None, what: str) -> None:
        """Every node of `kind` computes with `wanted` from now on."""
        if _keeps(wanted):
            return
        for n in self.nodes:
            if n["kind"] == kind and n["params"].get("model") != wanted:
                was = n["params"].get("model")
                n["params"] = {**n["params"], "model": wanted}
                self.report.append(f"{n['node_id']}: {what} {was!r} -> {wanted!r} "
                                   f"(its items are computed again)")

    def drop(self, node_id: str) -> None:
        """The node and every edge that touches it, gone."""
        self.nodes[:] = [n for n in self.nodes if n["node_id"] != node_id]
        self.edges[:] = [e for e in self.edges
                         if node_id not in (e["from_node"], e["to_node"])]

    def add(self, node_id: str, kind: str, params: dict, label: str, aspects,
            pos: tuple[float, float]) -> None:
        if node_id in self.by_id:
            self.drop(node_id)
            self.report.append(f"{node_id}: replaced")
        n = {"node_id": node_id, "kind": kind, "params": params, "label": label,
             "aspects": aspects, "pos_x": pos[0], "pos_y": pos[1]}
        self.nodes.append(n)
        self.by_id[node_id] = n

    def edge(self, a: str, b: str, port: str = "out", into: str = "in",
             precedence: int = 0) -> None:
        self.edges.append({"from_node": a, "from_port": port, "to_node": b,
                           "to_port": into, "waypoints": [],
                           **({"precedence": precedence} if precedence else {})})


def _spine(r: _Rewiring) -> tuple[dict, dict, dict, dict]:
    """The per-page switch, the page divider, the page text's composition
    and the page projection — the four nodes the rebuild hangs on."""
    layout = _one(r.nodes, "pdf:layout_route", "the per-page switch")
    divider = _one(r.nodes, "pdf:extract", "the page divider")
    compose_ids = [t for t in _targets(r.edges, layout["node_id"], "native")
                   if r.by_id[t]["kind"] == "text.compose"]
    if len(compose_ids) != 1:
        raise Shape("the switch's `native` port must feed exactly one text.compose")
    compose = r.by_id[compose_ids[0]]
    page_projs = [r.by_id[t] for t in _targets(r.edges, compose["node_id"])
                  if r.by_id[t]["kind"] == "store.item"]
    if len(page_projs) != 1:
        raise Shape("the page text must feed exactly one store.item (the page projection)")
    return layout, divider, compose, page_projs[0]


def _read_scans(r: _Rewiring, layout: dict, compose: dict, ocr_model: str,
                cx: float, cy: float, ocr_engine: str = OCR_ENGINE) -> None:
    """1. Scans: Tesseract reads every page without a usable text layer, at
    every level — a scan nobody can find by its words is not minimal, it is
    gone — and PaddleOCR-VL reads again what Tesseract read weakly (a table,
    fragments) or not at all, at standard and full (2026-11-03, "A scan
    is read by Tesseract first"). At minimal a weak page keeps
    Tesseract's words; where the model runs, its edge ranks first."""
    for t in _targets(r.edges, layout["node_id"], "vlm"):
        if r.by_id.get(t, {}).get("kind") == "pdf:transcribe":
            r.drop(t)
            r.by_id.pop(t, None)
            r.report.append(f"{t}: pdf:transcribe removed (was at full)")
    r.add("ocr_text", "pdf:blocks_ocr", {}, "Scan-Seiten lesen (Tesseract)",
          list(ALL_TIERS), (cx - 480, cy + 140))
    r.edge(layout["node_id"], "ocr_text", "vlm")
    for read in ("out", "weak"):
        r.edge("ocr_text", compose["node_id"], read, into=node_types.P_TEXT)
    r.report.append("ocr_text: pdf:blocks_ocr (Tesseract, no model) feeds the page text at every level")
    if not ocr_model:
        # No OCR model on this installation: Tesseract's reading is the scan's.
        if "ocr_page" in r.by_id:
            r.drop("ocr_page")
            r.by_id.pop("ocr_page", None)
        r.report.append("ocr_page: none — no OCR model, Tesseract reads every scan")
        return
    ocr_params = {"model": ocr_model}
    if "engine" in node_types.get("pdf:blocks_vlm").params:
        ocr_params["engine"] = ocr_engine
    r.add("ocr_page", "pdf:blocks_vlm", ocr_params,
          "Schwache Scan-Seiten lesen (PaddleOCR-VL)", list(VECTOR_TIERS),
          (cx - 240, cy + 140))
    for weak in ("weak", "empty"):
        r.edge("ocr_text", "ocr_page", weak)
    r.edge("ocr_page", compose["node_id"], into=node_types.P_TEXT, precedence=1)
    r.report.append(f"ocr_page: pdf:blocks_vlm ({ocr_model}) reads the pages Tesseract read "
                    f"weakly or not at all, at standard and full, and wins over it there")


def _native_arm_as_reading(r: _Rewiring, layout: dict, compose: dict) -> None:
    """Both arms reach the composition as READINGS (`text`), the way the
    Text-RAG seed draws it. The seeded Standard brought the native arm in on
    the subject port: with one arm on `in` and the other on `text`, the
    composition waits for the OCR's result on every page — and a page the
    switch sent the native way never gets one, so nothing downstream of the
    composition was ever owed (8040, run 2 of the Standard, 2026-10-13). On
    `text`, the two arrivals are alternatives: the switch's `native` verdict
    settles a digital page, the OCR's result a scanned one."""
    for e in r.edges:
        if (e["from_node"] == layout["node_id"] and e["to_node"] == compose["node_id"]
                and (e.get("to_port") or "in") != node_types.P_TEXT):
            e["to_port"] = node_types.P_TEXT
            r.report.append(f"{layout['node_id']} -> {compose['node_id']}: the native arm arrives as a reading (`text`), not as the subject")


def _publish_passages(r: _Rewiring, compose: dict, page_proj: dict,
                      embed_model: str, cx: float, cy: float) -> None:
    """2. The page is published at every level and embedded from
    minimal-plus up, and from standard up the passages carry vectors of
    their own beside it.

    Until 2026-12-19 this set `embed: false` on the page projection, and
    that switch is a parameter: in the step key, reachable by no level, so
    pages had no vector at any level and turning it on later re-published
    every page. The aspect decides now, as on every other projection; taking
    the parameter away re-keys the page projection once."""
    if page_proj["params"].get("embed", True) is False:
        page_proj["params"] = {k: v for k, v in page_proj["params"].items()
                               if k != "embed"}
        r.report.append(f"{page_proj['node_id']}: `embed: false` removed — the "
                        f"vector aspect decides (re-keys the page projection once)")
    page_proj["aspects"] = {"text": list(ALL_TIERS),
                            "vector": list(TEXT_VECTOR_TIERS)}
    r.add("chunk_page", "text.chunk", {}, "Passagen schneiden", list(VECTOR_TIERS),
          (cx + 240, cy + 140))
    r.edge(compose["node_id"], "chunk_page", into=node_types.P_TEXT)
    r.add("project_passage", "store.item", {"embed": True, "model": embed_model},
          "Passagen einbetten", {"text": list(VECTOR_TIERS), "vector": list(VECTOR_TIERS)},
          (cx + 480, cy + 140))
    r.edge("chunk_page", "project_passage", into=node_types.P_TEXT)
    r.report.append(f"chunk_page -> project_passage: passages embedded with {embed_model} at standard and full")


def _searchable_everywhere(r: _Rewiring) -> None:
    """3. The searchable copy of a scan is the reader's, and since 2026-11-03
    also where Tesseract's page reading is taken from: at every level,
    because the reading is."""
    for n in r.nodes:
        if n["kind"] == "pdf:searchable" and n.get("aspects") != list(ALL_TIERS):
            was = n.get("aspects")
            n["aspects"] = list(ALL_TIERS)
            r.report.append(f"{n['node_id']}: pdf:searchable at every level (was {was})")


def _read_deeply(r: _Rewiring, divider: dict, compose: dict, deep_model: str,
                 deep_max_tokens: int, embed_model: str,
                 cx: float, cy: float) -> None:
    """4. full: the deep reading of every page, an item beside the text."""
    r.add("analyze_page", "vision.analyze", {"model": deep_model, "max_tokens": int(deep_max_tokens)},
          "Seite tief lesen (tiefes VLM)", list(FULL), (cx + 240, cy + 280))
    r.edge(divider["node_id"], "analyze_page")
    r.edge(compose["node_id"], "analyze_page", into=node_types.P_TEXT)
    r.add("project_analysis", "store.item", {"model": embed_model},
          "Tiefenlesungen veröffentlichen", {"text": list(FULL), "vector": list(FULL)},
          (cx + 480, cy + 280))
    r.edge("analyze_page", "project_analysis", into=node_types.P_TEXT)
    r.report.append(f"analyze_page -> project_analysis: deep reading with {deep_model} at full only")


def _is_wordless_picture_file(src: dict) -> bool:
    """A step over whole files that makes a visual item without words."""
    try:
        nt = node_types.get(src["kind"])
    except KeyError:
        return False
    return (nt.input_type == content.FILE and bool(nt.output_type)
            and content.is_visual(nt.output_type)
            and not node_types.writes_text(nt))


def _look_at_pictures(r: _Rewiring, describe_model: str | None) -> None:
    """5. A file that IS a picture and carries no words: its description is
    its reading, at every level — published with the divider's empty text,
    nobody could ask anything about it (2026-10-14)."""
    looker = describe_model if not _keeps(describe_model) else DESCRIBE_MODEL
    for e in list(r.edges):
        src = r.by_id.get(e["from_node"])
        proj = r.by_id.get(e["to_node"])
        if (src is None or proj is None or proj["kind"] != "store.item"
                or (e.get("to_port") or "in") != node_types.P_TEXT):
            continue
        if not _is_wordless_picture_file(src):
            continue
        slug = src["node_id"].removeprefix("divide_")
        look = f"describe_{slug}"
        r.add(look, "vision.describe",
              {"model": looker, "prompt": prompts.PICTURE_READING_PROMPT,
               "max_tokens": pipelines.PICTURE_READING_MAX_TOKENS},
              "Bild lesen (VLM)", list(VECTOR_TIERS),
              (float(src.get("pos_x") or 0) + 240, float(src.get("pos_y") or 0)))
        r.edges.remove(e)
        r.edge(src["node_id"], look)
        r.edge(look, proj["node_id"], into=node_types.P_TEXT)
        r.report.append(f"{look}: {src['kind']} is read by {looker} and that is "
                        f"{proj['node_id']}'s text, at standard and full")


def _vision_at_no_vision_tiers(nodes: list[dict], edges: list[dict]) -> list[str]:
    """Every step that shows a model an image at a tier that promises none."""
    seeing: list[str] = []
    for tier in NO_VISION:
        seeing += [n for n in pipelines.vision_at(nodes, edges, tier)
                   if n not in seeing]
    return seeing


def _cap_vision_at_minimal(r: _Rewiring) -> set[str]:
    """6. No vision model at the lowest levels, whatever the graph had
    (2026-11-03, "At the lowest level no model looks at an image"): their
    descriptions promise none. Every step that shows a model an image and
    still runs at minimal or minimal-plus is capped to the levels above — a
    picture file's reading drawn before this rule, a group's copy of an
    older graph. The capped node ids are returned."""
    above = [t for t in ALL_TIERS if t not in NO_VISION]
    capped = set(_vision_at_no_vision_tiers(r.nodes, r.edges))
    for n in r.nodes:
        if n["node_id"] in capped:
            was = n.get("aspects")
            n["aspects"] = list(above)
            r.report.append(f"{n['node_id']}: {n['kind']} capped to {above} "
                            f"(was {was or 'inherited'}) — no vision model at "
                            f"{' or '.join(NO_VISION)}")
    return capped


def _from_standard_up(own) -> dict | None:
    """A projection's channels without the levels below standard, or None
    where its text channel does not run there anyway."""
    channels = dict(own) if isinstance(own, dict) else {"text": list(own or ALL_TIERS)}
    if not set(NO_VISION) & set(channels.get("text") or ()):
        return None
    channels["text"] = [t for t in channels["text"] if t not in NO_VISION]
    if "vector" in channels:
        channels["vector"] = [t for t in channels["vector"]
                              if t not in NO_VISION]
    return channels


def _in_tier_order(names) -> list[str]:
    return [t for t in ALL_TIERS if t in names] + \
        sorted(n for n in names if n not in ALL_TIERS)


def _tiers_in_order(r: _Rewiring) -> None:
    """7. Every gate minimal opens, minimal-plus opens too — the order of
    the tiers is in the annotations, not in the engine, and a file wanting
    minimal-plus would otherwise miss everything a graph drawn before it
    names `minimal` for. And no projection embeds at minimal: a text
    published there gets its vector from minimal-plus up, whatever the node
    said (a flat annotation let the vector follow the text, so sections and
    plain text were embedded at minimal and pages and sheets were not)."""
    low, plus = pipelines.TIER_MINIMAL, pipelines.TIER_MINIMAL_PLUS
    for n in r.nodes:
        own = n.get("aspects")
        if not own:
            continue
        channels = dict(own) if isinstance(own, dict) else {"text": list(own)}
        for channel, names in list(channels.items()):
            if low in (names or ()) and plus not in names:
                channels[channel] = _in_tier_order(set(names) | {plus})
        if n["kind"] == "store.item":
            text = channels.get("text") or []
            vector = channels.get("vector", text)
            if low in text:
                vector = _in_tier_order((set(vector) - {low})
                                        | set(TEXT_VECTOR_TIERS))
            else:
                vector = [t for t in vector if t != low]
            channels["vector"] = vector
            if n["params"].get("embed", True) is False:
                r.report.append(f"{n['node_id']}: keeps `embed: false` — it "
                                f"publishes text only at every level")
        changed = channels if isinstance(own, dict) or "vector" in channels \
            else channels["text"]
        if changed != own:
            n["aspects"] = changed
            r.report.append(f"{n['node_id']}: aspects {own} -> {changed}")


def _branch_of(seed_edges: list[dict], router: str, port: str,
               ports: set[str]) -> set[str]:
    """The seed's nodes only one router port reaches: a branch, without the
    file line every branch feeds (the attribute derivation)."""
    def below(heads):
        seen, todo = set(), list(heads)
        while todo:
            node = todo.pop()
            if node in seen:
                continue
            seen.add(node)
            todo += [e["to_node"] for e in seed_edges if e["from_node"] == node]
        return seen
    heads = {p: [e["to_node"] for e in seed_edges if e["from_node"] == router
                 and (e.get("from_port") or "out") == p] for p in ports}
    others = set().union(*(below(heads[p]) for p in ports if p != port))
    return below(heads[port]) - others


def _model_of(r: _Rewiring, kind: str, wanted: str | None) -> str:
    if not _keeps(wanted):
        return str(wanted)
    found = [n["params"].get("model") for n in r.nodes
             if n["kind"] == kind and n["params"].get("model")]
    return found[0] if found else node_types.get(kind).params["model"].default


def _missing_ports(seed_router: dict, have: set[str]) -> dict[str, list[dict]]:
    """The seed router's rules per port whose divider this graph lacks."""
    from mpa_corpus import plugins as contract
    missing: dict[str, list[dict]] = {}
    for rule in seed_router["params"].get("rules") or []:
        part = contract.subdivides(str(rule.get("value") or ""))
        divider = contract.produces(part) if part else None
        if divider and divider not in have:
            missing.setdefault(rule["id"], []).append(rule)
    return missing


def _wire_branch(r: _Rewiring, seed_edges: list[dict], seed_by_id: dict,
                 seed_router: str, router: str, branch: set[str]) -> None:
    """The seed's edges of a branch, onto this graph: the router's port
    from the graph's router, an edge out of the branch to the graph's one
    node of the same kind (the attribute derivation)."""
    for e in seed_edges:
        src, dst = e["from_node"], e["to_node"]
        if src not in branch and dst not in branch:
            continue
        e = copy.deepcopy(e)
        if src == seed_router:
            e["from_node"] = router
        elif src not in branch or dst not in branch:
            outside = dst if src in branch else src
            kind = seed_by_id[outside]["kind"]
            same = [n["node_id"] for n in r.nodes
                    if n["kind"] == kind and n["node_id"] not in branch]
            if len(same) != 1:
                r.report.append(f"{src} -> {dst}: not wired, the graph has "
                                f"{len(same)} {kind}")
                continue
            e["from_node" if outside == src else "to_node"] = same[0]
            r.report.append(f"{same[0]}: a new input from "
                            f"{src if outside == dst else dst} (keyed anew)")
        r.edges.append(e)


def _draw_missing_branches(r: _Rewiring, embed_model: str,
                           describe_model: str | None,
                           meta_model: str | None) -> None:
    """0. A kind of file a plugin divides today and this graph has no
    branch for gets the branch the seed draws for it (the plain-text
    sections on a Standard drawn before 2026-12-16), hung off the graph's
    one file router on a port of its own. Only the router's new rules, the
    branch and what the branch feeds (the attribute derivation, keyed anew
    for its new input; no model) move."""
    seed_nodes, seed_edges = pipelines._seed_graph(
        _model_of(r, "vision.describe", describe_model),
        _model_of(r, "llm.extract", meta_model), embed_model)
    seed_by_id = {n["node_id"]: n for n in seed_nodes}
    seed_router = next((n for n in seed_nodes if n["kind"] == ROUTER), None)
    missing = _missing_ports(seed_router, {n["kind"] for n in r.nodes}) \
        if seed_router else {}
    if not missing:
        return
    routers = [n for n in r.nodes if n["kind"] == ROUTER]
    if len(routers) != 1:
        r.report.append(f"no branch drawn for {sorted(missing)}: the graph has "
                        f"{len(routers)} file routers, not one")
        return
    router = routers[0]
    ports = {rule["id"] for rule in seed_router["params"]["rules"]}
    taken = {str(rule.get("id")) for rule in router["params"].get("rules") or []}
    bottom = max((float(n.get("pos_y") or 0) for n in r.nodes), default=0.0)
    for port, port_rules in sorted(missing.items()):
        branch = _branch_of(seed_edges, seed_router["node_id"], port, ports)
        clash = sorted(b for b in branch if b in r.by_id)
        if port in taken or clash:
            r.report.append(f"no branch drawn for port {port!r}: "
                            f"{'the port' if port in taken else clash} already "
                            f"in the graph")
            continue
        shift = bottom + 400 - min(float(seed_by_id[b].get("pos_y") or 0)
                                   for b in branch)
        for node_id in sorted(branch):
            n = copy.deepcopy(seed_by_id[node_id])
            n["pos_y"] = float(n.get("pos_y") or 0) + shift
            r.nodes.append(n)
            r.by_id[node_id] = n
        bottom = max(float(r.by_id[b]["pos_y"]) for b in branch)
        _wire_branch(r, seed_edges, seed_by_id, seed_router["node_id"],
                     router["node_id"], branch)
        router["params"] = {**router["params"], "rules": [
            *(router["params"].get("rules") or []), *copy.deepcopy(port_rules)]}
        taken.add(port)
        r.report.append(f"{router['node_id']}: port {port!r} for "
                        f"{', '.join(rule['value'] for rule in port_rules)} — "
                        f"branch {', '.join(sorted(branch))} drawn as the seed draws it")


def _narrow_capped_projections(r: _Rewiring, capped: set[str]) -> None:
    """A projection whose only text was a capped step narrows its text
    channel with it, or it would publish nothing at the lowest level and
    warn that nothing covers it."""
    for n in r.nodes:
        if n["kind"] != "store.item":
            continue
        arms = [e["from_node"] for e in r.edges if e["to_node"] == n["node_id"]
                and (e.get("to_port") or "in") == node_types.P_TEXT]
        if not arms or not all(a in capped for a in arms):
            continue
        channels = _from_standard_up(n.get("aspects"))
        if channels is not None:
            n["aspects"] = channels
            r.report.append(f"{n['node_id']}: publishes from standard up, with "
                            f"its only reading")


def rebuild(nodes: list[dict], edges: list[dict], *,
            embed_model: str | None = EMBED_MODEL, ocr_model: str = OCR_MODEL,
            ocr_engine: str = OCR_ENGINE, deep_model: str = DEEP_MODEL, deep_max_tokens: int = DEEP_MAX_TOKENS,
            describe_model: str | None = DESCRIBE_MODEL,
            meta_model: str | None = META_MODEL,
            ) -> tuple[list[dict], list[dict], list[str]]:
    """The rewired graph and a report, one line per change. Pure: the inputs
    are copied, nothing is saved.

    `embed_model`, `describe_model` and `meta_model` name the model every
    node of their kind computes with from now on; `KEEP` (or None) leaves the
    graph's own, and for the embedding that is what the page projection has."""
    r = _Rewiring(nodes, edges)
    r.switch("vision.describe", describe_model, "describer")
    r.switch("llm.extract", meta_model, "metadata model")
    r.switch("store.item", embed_model, "embedding model")

    layout, divider, compose, page_proj = _spine(r)
    if _keeps(embed_model):
        embed_model = page_proj["params"].get("model") \
            or node_types.get("store.item").params["model"].default
    cx, cy = float(compose.get("pos_x") or 0), float(compose.get("pos_y") or 0)

    _draw_missing_branches(r, embed_model, describe_model, meta_model)

    _read_scans(r, layout, compose, ocr_model, cx, cy, ocr_engine)
    _native_arm_as_reading(r, layout, compose)
    _publish_passages(r, compose, page_proj, embed_model, cx, cy)
    _searchable_everywhere(r)
    _read_deeply(r, divider, compose, deep_model, deep_max_tokens, embed_model,
                 cx, cy)
    _look_at_pictures(r, describe_model)
    _tiers_in_order(r)
    _narrow_capped_projections(r, _cap_vision_at_minimal(r))
    return r.nodes, r.edges, r.report


def retrieval_params(reranker: str = RERANKER_MODEL,
                     candidates: int = RERANK_CANDIDATES) -> dict | None:
    reranker = (reranker or "").strip()
    if not reranker:
        return None
    return {"reranker_model": reranker, "rerank_candidates": int(candidates)}


def pipeline_named(conn, name: str) -> dict | None:
    for p in pipelines.list_pipelines(conn):
        if p["name"] == name:
            return p
    return None


def routes(nodes: list[dict], extra: tuple[str, ...] = ()) -> list[str]:
    """One line per model the graph (and the query side) will call, with the
    road it takes on THIS installation: a vLLM service of the orchestrator, or
    Ollama. Read from the host's model table when the host is importable."""
    models = sorted({n["params"]["model"] for n in nodes if n["params"].get("model")}
                    | {m for m in extra if m})
    try:
        from backend.services import llm
    except Exception:       # noqa: BLE001 — the engine alone cannot say
        return [f"model {m}: route unknown here" for m in models]
    out = []
    for m in models:
        slug = llm.compat_service(m)
        out.append(f"model {m}: " + (f"vLLM service {slug}" if slug else "Ollama (native)"))
    return out


def _say_plan(pipeline: dict, name: str, nodes: list[dict], edges: list[dict],
              report: list[str], params: dict | None, out) -> None:
    out(f"pipeline {pipeline['id']} {name!r}: {len(pipeline['nodes'])} -> {len(nodes)} nodes, "
        f"{len(pipeline['edges'])} -> {len(edges)} edges")
    for line in report:
        out("  " + line)
    out(f"  retrieval_params: {json.dumps(params, ensure_ascii=False)}")
    for line in routes(nodes, extra=((params or {}).get("reranker_model"),)):
        out("  " + line)


def _refuse_or_warn(nodes: list[dict], edges: list[dict], problems: list,
                    out) -> None:
    """Refuse a rewired graph that does not validate or that still shows a
    model an image at the lowest level; else say its warnings."""
    if problems:
        out("REFUSED — the rewired graph does not validate:")
        for p in problems:
            out("  " + p)
        raise SystemExit(2)
    # The promise of the lowest levels, said in the plan and held: what still
    # shows a model an image there is a graph this rebuild did not understand.
    seeing = _vision_at_no_vision_tiers(nodes, edges)
    where = " or ".join(NO_VISION)
    out(f"  vision models at {where}: {', '.join(seeing) or 'none'}")
    if seeing:
        out(f"REFUSED — a vision model would run at {where}")
        raise SystemExit(2)
    for w in pipelines.warnings(nodes, edges):
        out(f"  warning {w.get('node_id')}: {w.get('code')}")


def _offer_the_tier(conn, save: bool, out) -> None:
    """An operator's own list of levels (`aspects.LEVELS_SETTING`, the
    installation's or a group's) was written before minimal-plus and would
    hide it from every picker: it gets the seed's entry after `minimal`. A
    list without `minimal` is somebody's own scale and is left alone."""
    import json
    from mpa_corpus import aspects
    from mpa_corpus import settings as engine_settings
    plus = next(lv for lv in pipelines.SEED_LEVELS
                if lv["id"] == pipelines.TIER_MINIMAL_PLUS)
    for key, raw in sorted(engine_settings.get_settings(conn).items()):
        if key != aspects.LEVELS_SETTING \
                and not key.startswith(aspects.LEVELS_SETTING + "@"):
            continue
        try:
            levels = aspects.clean_levels(json.loads(raw)) if raw else []
        except (ValueError, TypeError):
            continue
        ids = [lv["id"] for lv in levels]
        if plus["id"] in ids or pipelines.TIER_MINIMAL not in ids:
            continue
        at = ids.index(pipelines.TIER_MINIMAL) + 1
        levels.insert(at, aspects.as_levels([plus])[0])
        out(f"  levels {key}: {plus['id']} offered after minimal")
        if save:
            engine_settings.set_setting(
                key, json.dumps(levels, ensure_ascii=False), conn)


def _revise(conn, pipeline: dict, out) -> None:
    """The editor's "Speichern": the draft goes INTO the run a save targets
    — the adopted one where it is this pipeline's, else the newest — so the
    version everybody reads stops computing the old graph. A new run beside
    it would leave the adopted one keeping itself current with the old
    wiring."""
    from mpa_corpus import runs as runs_data

    target = runs_data.save_target(conn, pipeline["id"])
    if target is None:
        out("nothing to revise — the pipeline never ran; use --start")
        return
    run, removed = runs_data.revise(conn, int(target["id"]),
                                    pipelines.get_pipeline(conn, pipeline["id"]))
    out(f"revised run {run['id']} with the draft "
        f"(removed: {removed or 'nothing'})")


def _start(conn, pipeline: dict, activate: bool, out) -> None:
    from mpa_corpus import runs as runs_data

    run = runs_data.start(conn, pipelines.get_pipeline(conn, pipeline["id"]))
    out(f"started run {run['id']} (Lauf {run.get('number')})")
    if activate:
        runs_data.activate(conn, int(run["id"]))
        out(f"run {run['id']} is the adopted data state")


def apply(conn, name: str, *, save: bool, start: bool, activate: bool,
          revise: bool = False,
          embed_model: str | None, ocr_model: str, deep_model: str,
          deep_max_tokens: int, reranker: str, rerank_candidates: int,
          ocr_engine: str = OCR_ENGINE,
          describe_model: str | None = DESCRIBE_MODEL,
          meta_model: str | None = META_MODEL,
          out=print) -> dict | None:
    """Plan (and with `save` perform) the rebuild of the pipeline called
    `name`. Returns the saved pipeline, or None on a dry run."""
    pipeline = pipeline_named(conn, name)
    if pipeline is None:
        raise SystemExit(f"no pipeline named {name!r}")
    nodes, edges, report = rebuild(pipeline["nodes"], pipeline["edges"],
                                   embed_model=embed_model, ocr_model=ocr_model,
                                   ocr_engine=ocr_engine, deep_model=deep_model, deep_max_tokens=deep_max_tokens,
                                   describe_model=describe_model, meta_model=meta_model)
    problems = pipelines.validate(nodes, edges)
    params = retrieval_params(reranker, rerank_candidates)
    _say_plan(pipeline, name, nodes, edges, report, params, out)
    _refuse_or_warn(nodes, edges, problems, out)
    _offer_the_tier(conn, save, out)
    if not save:
        out("dry run — nothing saved (add --save)")
        return None
    saved = pipelines.save_graph(conn, pipeline["id"], nodes, edges)
    pipelines.update_meta(conn, pipeline["id"], {"retrieval_params": params or {}})
    out(f"saved the draft of pipeline {pipeline['id']}")
    if revise:
        _revise(conn, pipeline, out)
    elif start or activate:
        _start(conn, pipeline, activate, out)
    return saved


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--name", default=NAME)
    ap.add_argument("--embed", default=EMBED_MODEL,
                    help=f"embedding model of EVERY projection (default {EMBED_MODEL}; "
                         f"'{KEEP}' = the page projection's)")
    ap.add_argument("--describe-model", default=DESCRIBE_MODEL,
                    help=f"model of every vision.describe (default {DESCRIBE_MODEL}; '{KEEP}' = unchanged)")
    ap.add_argument("--meta-model", default=META_MODEL,
                    help=f"model of every llm.extract (default {META_MODEL}; '{KEEP}' = unchanged)")
    ap.add_argument("--ocr-model", default=OCR_MODEL)
    ap.add_argument("--ocr-engine", default=OCR_ENGINE,
                    choices=("full", "tesseract_regions"),
                    help="tesseract_regions = no PaddleOCR-VL parser service")
    ap.add_argument("--deep-model", default=DEEP_MODEL)
    ap.add_argument("--deep-max-tokens", type=int, default=DEEP_MAX_TOKENS)
    ap.add_argument("--reranker", default=RERANKER_MODEL, help="empty = none")
    ap.add_argument("--rerank-candidates", type=int, default=RERANK_CANDIDATES)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--start", action="store_true")
    ap.add_argument("--activate", action="store_true")
    ap.add_argument("--revise", action="store_true",
                    help="write the draft into the run a save targets (the adopted "
                         "one, else the newest) instead of starting a new one")
    args = ap.parse_args(argv)
    if not (args.dry_run or args.save):
        ap.error("say --dry-run or --save")

    from backend.data import connect
    from backend.services import corpus
    # The host first, as the other tools do: without it the settings port is
    # None, and `--activate` adopted nothing and said it had.
    corpus.configure()
    corpus.load_plugins()
    conn = connect()
    try:
        if args.revise and (args.start or args.activate):
            ap.error("--revise writes into a run; --start/--activate make a new one")
        apply(conn, args.name, save=args.save, start=args.start, activate=args.activate,
              revise=args.revise,
              embed_model=args.embed, ocr_model=args.ocr_model,
              ocr_engine=args.ocr_engine, deep_model=args.deep_model,
              deep_max_tokens=args.deep_max_tokens, reranker=args.reranker,
              rerank_candidates=args.rerank_candidates,
              describe_model=args.describe_model, meta_model=args.meta_model)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
