"""The values that cross the plugin contract: what a handler returns
(`Made`, `Result`, `Media`, ...), what the host answers it (`Answer`,
`Rendition`), and the one error that is not about an item
(`HostUnreachable`)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Made:
    """One item the step produced.

    `locator` must use the keys the item's content type declared — the host
    checks that before it writes, because a viewer handed an address it cannot
    read is worse than no address at all.

    `text` and `label` are two different claims and both are searched. `text`
    is a READING of the item — a page's text layer, a sheet's cells as text —
    and a later step may outbid it: it is a candidate, and the pipeline's
    projection decides which version is the live one. `label` is what YOU
    already know and nothing supersedes — a crop's caption, a table's exact
    cell text, a sheet's name. Send a caption as `label` and not as `text`, or
    the first model that says something about the item replaces it."""
    text: str | None = None
    label: str | None = None
    locator: dict = field(default_factory=dict)
    ordinal: int | None = None
    meta: dict = field(default_factory=dict)
    blob_ref: str | None = None
    parent_id: int | None = None

    def payload(self, index: int) -> dict:
        out: dict[str, Any] = {"ordinal": index if self.ordinal is None
                               else self.ordinal}
        if self.text is not None:
            out["text"] = self.text
        if self.label is not None:
            out["label"] = self.label
        if self.locator:
            out["locator"] = self.locator
        if self.meta:
            out["meta"] = self.meta
        if self.blob_ref:
            out["blob_ref"] = self.blob_ref
        if self.parent_id is not None:
            out["parent_id"] = self.parent_id
        return out


@dataclass
class Answer:
    """What one model call came back with.

    `ok` says whether it arrived at all. A model that answered with nothing is
    `ok` and empty — those are different failures and a handler usually wants
    to treat them differently: an empty answer is worth one retry, a refused
    connection is not."""
    ok: bool
    text: str = ""
    error: str | None = None
    #: Wall time of the call, when the host measured one. For a `detail` line,
    #: not for a decision.
    duration_s: float | None = None


@dataclass
class Rendition:
    """The whole file again, in a form something can use.

    Not a part and not an item: the SAME file, said differently — the
    searchable PDF a scan is OCR'd into, a PDF preview of a spreadsheet, an
    HTML rendering of an email. What makes them one idea is that they answer
    "give me the bytes of this file" with different bytes, for a stated reason.

    `kind` is a bare word you choose and the host does not interpret; it serves
    what a reader asks for by name. `searchable` is the one the platform itself
    asks for, so producing a searchable variant of a format the built-in reader
    can open puts it in front of that reader without another line anywhere.

    The bytes go in a blob you were given a key for; this records where. A
    plugin that wants to HOLD bytes of its own is a storage plugin and a
    different contribution."""
    kind: str
    blob_ref: str
    media_type: str = "application/octet-stream"
    #: Machine-shaped extras about this form, shown as JSON — same contract as
    #: `Result.detail`.
    detail: dict | None = None
    #: Why producing this form went wrong — ONE sentence, for a person; same
    #: contract as `Result.error`. Folded into `detail` by `payload` so the
    #: host reads one place.
    error: str | None = None

    def payload(self) -> dict:
        out = {"kind": self.kind, "blob_ref": self.blob_ref,
               "media_type": self.media_type}
        # `error` lives IN `detail`, under the key the host reads for the
        # message it shows (`_error_rows`). One place, so a plugin that sets
        # both does not get two half-answers.
        detail = dict(self.detail or {})
        if self.error:
            detail["error"] = str(self.error)[:300]
        if detail:
            out["detail"] = detail
        return out


@dataclass
class Result:
    """What a handler says about ONE item.

    `outcome` is the port the item leaves through and must be one the node
    declared — the host refuses an undeclared one rather than routing items
    into a branch the graph does not draw.

    Returning nothing at all for an item is legitimate and means "not done":
    the host leaves it pending rather than settling something nobody touched.

    There is no `ordinal` here, and `Made.ordinal` is a different thing. Where
    an item SITS is the host's (`items.make`, promise 2): a maker asks for an
    order by the ordinals it gives its `Made` entries, and the host turns those
    into positions. A step that reads an item that already exists is not making
    it and cannot move it. The field was here, no plugin ever set it, and its
    default quietly published every reading at position 0.
    """
    outcome: str = "out"
    text: str | None = None
    locator: dict = field(default_factory=dict)
    items: list[Made] = field(default_factory=list)
    #: A whole-file form this step produced — see `Rendition`.
    rendition: "Rendition | None" = None
    #: What this step knows ABOUT the file, `{field: value or [values]}` under
    #: the BARE names you declared with `Plugin.field` — the host prefixes your
    #: namespace, as it does for a kind and a type.
    #:
    #: The COMPLETE statement of this step, not an addition: a field you leave
    #: out is a field you no longer claim, and the host removes what you said
    #: before. Anything else and a rule that stopped matching would leave its
    #: last verdict standing forever. `{}` says "I looked and know nothing";
    #: None says "not my business", and leaves the previous statement alone.
    #:
    #: Only from a node declared `attributes=True`, and only from one that
    #: works on `mpa/file` — see `Plugin.node`.
    attributes: dict[str, Any] | None = None
    #: Why this item did not work out — ONE sentence, for a person.
    #:
    #: It is the line under the item in the step's error list and the line at
    #: the top of its failure page, so write it the way you would write it to
    #: somebody who cannot see your code: what you were trying to do and what
    #: was wrong with the item, not a stack frame. It is truncated at 300
    #: characters and it is the LATEST one — the host keeps no history.
    #:
    #: The SDK fills it for you when a handler raises. Set it yourself when you
    #: return `outcome="error"` (or your own failure port) deliberately, which
    #: is the case nothing could fill in: an item you looked at, decided
    #: against, and would otherwise settle with no explanation anywhere.
    error: str | None = None
    #: Anything else about this run of this item, stored as-is beside `error`
    #: and shown as JSON. Machine-shaped: counts, a confidence, the model that
    #: answered. `error` is the sentence; this is the evidence.
    detail: dict | None = None

    def payload(self, item_id: int) -> dict:
        out: dict[str, Any] = {"item_id": item_id, "outcome": self.outcome}
        if self.text is not None:
            out["text"] = self.text
        if self.locator:
            out["locator"] = self.locator
        if self.items:
            out["items"] = [m.payload(i) for i, m in enumerate(self.items)]
        if self.rendition is not None:
            out["rendition"] = self.rendition.payload()
        if self.attributes is not None:
            out["attributes"] = {str(k): v for k, v in self.attributes.items()}
        # `error` lives IN `detail`, under the key the host reads for the
        # message it shows (`_error_rows`). One place, so a plugin that sets
        # both does not get two half-answers.
        detail = dict(self.detail or {})
        if self.error:
            detail["error"] = str(self.error)[:300]
        if detail:
            out["detail"] = detail
        return out


@dataclass
class Media:
    """A rendering of one item: bytes, and what they are.

    Not a stored artefact — a FUNCTION of the item. A page raster and a figure
    crop are both determined by the file's bytes and the item's locator, so a
    plugin computes them on demand and nothing has to own, migrate or garbage
    collect them. That is also why this is not `Made(blob_ref=…)`: a plugin
    that had to STORE its renderings would have to be a storage plugin to draw
    a thumbnail."""
    data: bytes
    media_type: str = "application/octet-stream"
    #: How long the host may serve this without asking again. A rendering of an
    #: item of a given generation cannot change, so the default is generous;
    #: the generation is in the address, so a changed file addresses differently.
    max_age: int = 86400


@dataclass
class Capability:
    """One thing this plugin can or cannot do right now.

    NOT the same question as "is the plugin reachable", which the host already
    answers by asking. This is the one it cannot: a service that is up, answers
    every call, and is missing the binary, the model or the mount that half its
    nodes need. Until now the only way that could be seen was a step failing
    one item at a time, which reads like broken input rather than a broken
    deployment.

    `id` is a bare name — the host namespaces it (`pdf/tesseract`), like
    everything else a plugin contributes. `detail` is for a person reading a
    status page: what is missing and, where you can, what to do about it.
    """
    id: str
    ok: bool
    detail: str = ""

    def payload(self) -> dict:
        return {"id": self.id, "ok": bool(self.ok), "detail": self.detail}


class HostUnreachable(LookupError):
    """The host could not be reached from this plugin.

    The mirror of the host's own `PluginUnreachable`, and it exists for the
    same reason: an item is not at fault because a service was restarting.
    Everything a plugin does with the host — fetching the bytes, handing back a
    rendition, spending a model — crosses a network the item knows nothing
    about, and the SDK turns any exception out of a handler into a FINAL error
    result for the item that was in hand. One rollout was enough to show what
    that costs: a single `Connection refused` while the host's own pod was
    coming up settled the only report in the corpus as permanently failed, at
    zero attempts, and no backoff applied because nothing had raised.

    Raised instead of `LookupError` when the failure is transport rather than
    an answer: no connection, a timeout, or a 5xx the host chose. A 404 stays
    an item error, because that is the host answering about THIS item.

    Handlers do not catch it — that is the point. It leaves the slice, `/run`
    answers 503, and the host reads that the way it reads any unreachable
    plugin: hold the step, back off, charge nobody. A plugin whose work reaches
    the host by some other route (`wake_model` returning False) raises it
    itself to say the same thing.

    A subclass of `LookupError` so that a handler written against the older
    contract, which caught what `fetch` used to raise, still catches this.
    """
