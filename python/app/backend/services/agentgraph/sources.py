"""Source registry `[Quelle N]` as a JSON-serializable state dict.

The classic engine keeps a `_Sources` object; here the registry must live in
graph state and survive checkpointing, so it is a plain dict:

    {"map": {"file\\x00place": n, ...}, "info": {"1": {no,file,place,matches,...}}}

Numbering is max+1 (not len+1) so it survives a partially-restored, possibly
non-contiguous registry. The registry is threaded through a turn by REFERENCE
inside the (single-threaded) tools node and merged back into state once — this
mirrors the classic engine's shared `q` and avoids per-tool reducer collisions.
`merge()` is the reducer for the rare case two updates race (subagent results).
"""
from __future__ import annotations

_SEP = "\x00"

#: What a citation says about the report it points into, BESIDE its name.
#:
#: `facts` is the list this corpus declares a hit row shows
#: (`mpa_corpus.fields`, `display="line"`), already labelled and in the
#: declared order — the registry does not know which facts exist and must not,
#: for the same reason it does not know what kind of place it is holding.
#:
#: It was four of the MPA's, named one by one: `mpa_no`, `doc_type`, `project`,
#: `customer` — this registry knowing the vocabulary of one archive.
_META_KEYS = ("facts",)

#: What a citation reads as, beside the report's name: "S. 12", "Blatt
#: Zugversuch", "Folie 4". A STRING, rendered by the type that owns the item
#: (`content.render_locator`) before it ever gets here — the registry does not
#: know what kind of place it is holding and must not, or it would have an
#: opinion about which kinds exist.
#:
#: It was `page`, an integer, and every surface that showed a citation put the
#: word "Seite" in front of it. That is right for a report and wrong for the
#: first file that is not one, and it was wrong in the browser, in the dossier,
#: in the answer text and in the trace at the same time — one field's shape
#: spread across four places that each had to be told what a page is. Nothing
#: writes the integer any more and nothing reads it.
PLACE = "place"

#: What a citation POINTS AT, since stage 7: the file, the generation those
#: bytes were, the item and its locator. A report name and a page number are
#: neither unique (two generations of a file have the same page 7) nor general
#: (a sheet, a slide, a plugin's own kind of part have no page number at all) —
#: and the locator is the type's own shape, which only the viewer that declared
#: it interprets.
#:
#: Absent on every citation stored before this existed, which is why nothing
#: here requires them.
_ADDRESS_KEYS = ("file_id", "file_version", "item_type", "item_id", "locator")
#: Public for the swarm's `found` event (subagents.py), which carries a
#: worker's find with its address so the page can open it while the swarm
#: still runs — the same five keys the merge folds into the parent.
ADDRESS_KEYS = _ADDRESS_KEYS

#: Everything a citation carries besides its number, its report, its
#: place and the terms it matched. Public because a subagent's registry
#: is folded into its parent's, and folding it by hand is how the
#: address came to be dropped there: the four metadata keys were named
#: one by one and the five address keys were not named at all, so a
#: citation a subagent produced opened at the report and not at the
#: passage it had just quoted.
INFO_KEYS = _META_KEYS + _ADDRESS_KEYS
_INFO_KEYS = INFO_KEYS


def new() -> dict:
    return {"map": {}, "info": {}}


def _next_no(reg: dict) -> int:
    nums = [int(n) for n in reg["info"]]
    return (max(nums) + 1) if nums else 1


def _key(file: str, place: str | None, figure: dict | None,
         address: dict | None = None) -> str:
    """Registry key of a citation — what makes two finds the same source.

    A citation that knows its item is keyed BY that item: the same page found
    by the keyword search and by the vector search is one source, and the same
    page number in two generations of a file is not. That is every local
    citation the tools produce. What is left over is keyed by the report and
    the place within it as it READS — a citation restored out of a chat stored
    before addresses existed."""
    address = address or {}
    if address.get("item_type") and address.get("item_id") is not None:
        key = f"{address['item_type']}{_SEP}{address['item_id']}"
    else:
        pkey = place or ""
        key = (f"{file}{_SEP}{pkey}{_SEP}{figure['image_key']}"
               if figure else f"{file}{_SEP}{pkey}")
    return key


def register(reg: dict, file: str, place: str | None,
             matches: list[str] | None = None, figure: dict | None = None,
             **meta) -> int:
    """Register (file, place) and return its source number, mutating `reg`.
    Merges newly found terms (drive the yellow PDF highlight) across searches.
    `place` may be None for a DOCUMENT-LEVEL citation (e.g. document_info): the
    metadata is not tied to one place in the report, so the source carries none
    and the frontend shows only the report (a click still opens it at its
    start).
    `figure` (image_key, bbox, kind, caption, …) makes the citation a renderable
    figure/table node: the frontend shows the crop inline instead of only a page
    link. A figure gets its OWN source number (keyed by image_key), so several
    figures on one page do not collapse onto the page citation.
    `file_id`/`file_version`/`item_type`/`item_id`/`locator` in
    `meta` are the citation's ADDRESS (see _ADDRESS_KEYS): what it points at,
    at the granularity the type of the thing defines."""
    key = _key(file, place, figure, meta)
    if key not in reg["map"]:
        n = _next_no(reg)
        reg["map"][key] = n
        info = {"no": n, "file": file,
                PLACE: (str(place) if place else None), "matches": [],
                **{k: meta.get(k) for k in _INFO_KEYS}}
        if figure:
            info["figure"] = figure
        reg["info"][str(n)] = info
    n = reg["map"][key]
    if matches:
        info = reg["info"][str(n)]
        seen = {w.lower() for w in info["matches"]}
        info["matches"] += [w for w in matches if w and w.lower() not in seen]
    return n


def merge(a: dict | None, b: dict | None) -> dict:
    """Reducer: fold registry `b` into `a`. Keeps `a`'s numbering; a citation of
    `b`'s that `a` already holds under a different number is remapped onto
    `a`'s, and one `a` has never seen is appended above the current max. Match
    lists union."""
    if not a:
        return b or new()
    if not b:
        return a
    out = {"map": dict(a["map"]), "info": {k: dict(v) for k, v in a["info"].items()}}
    for key, _bn in b["map"].items():
        binfo = b["info"][str(_bn)]
        file, place = binfo["file"], binfo.get(PLACE)
        n = register(out, file, place, matches=binfo.get("matches"),
                     figure=binfo.get("figure"),
                     **{k: binfo.get(k) for k in _INFO_KEYS})
        _ = n
    return out


def restore(reg: dict, s: dict) -> None:
    """Re-register a persisted citation under its ORIGINAL number (chat load).
    `place` may be absent/None for a document-level citation."""
    try:
        n, file = int(s["no"]), s["file"]
    except (KeyError, TypeError, ValueError):
        return
    place = s.get(PLACE)
    place = str(place) if place else None
    fig = s.get("figure")
    # Keyed the way it was keyed when it was stored, or two place citations
    # into one report would restore onto one key and the second would take the
    # first's number in any turn that cited that report again.
    key = _key(file, place, fig, s)
    reg["map"][key] = n
    info = {"no": n, "file": file, PLACE: place,
            "matches": list(s.get("matches") or []),
            **{k: s.get(k) for k in _INFO_KEYS}}
    if fig:
        info["figure"] = fig
    reg["info"][str(n)] = info


def items(reg: dict | None) -> list[dict]:
    if not reg:
        return []
    return [reg["info"][str(n)] for n in sorted(int(k) for k in reg["info"])]
