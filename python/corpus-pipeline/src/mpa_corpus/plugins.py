"""What a plugin says about itself, and what the host does with it.

A plugin is a service that CONTRIBUTES: node kinds for the pipeline, content
types for the corpus, a viewer for the browser, a place for bytes to live. It
says so in a manifest, the host fetches that manifest once at startup, caches
it, and from then on the plugin's contributions are indistinguishable from the
built-in ones — a node kind from a manifest is a `NodeType` in the same
registry, a content type is a `ContentType` in the same registry.

Three things here are load-bearing and none of them is obvious.

**The version enters the fingerprint.** `plugin_id@version` is hashed into
`step_key` alongside the kind and the parameters, because a plugin's code is as
much an input to its output as a prompt is. Without it, upgrading a plugin
would silently reuse results the old code produced, under keys the new code
would have computed differently — the exact failure `test_step_contract.py`
exists to prevent, arriving from outside the repository.

**A manifest that changed under an unchanged version is refused.** That is the
same failure wearing a disguise: if the digest of what a plugin serves today
differs from the digest cached under the same version string, then either the
plugin was rebuilt without bumping its version or something is answering that
is not the plugin. Both make the fingerprint a lie. The host refuses to enable
it and says which.

**A plugin being down is not the corpus being down.** The manifest is cached in
the database with a timestamp, so a pipeline stays openable, fingerprintable
and queryable while the plugin that contributed a step is unreachable. Only
RUNNING that step fails.

Kinds and types are namespaced by the plugin id (`pdf:transcribe`,
`pdf/page`), and the host does the prefixing rather than trusting the plugin to
— which is what keeps two plugins from claiming the same name and keeps any of
them from claiming a built-in one.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field

from mpa_corpus import capabilities
from mpa_corpus import content
from mpa_corpus import fields
from mpa_corpus import nodes as node_types
from mpa_corpus import runtime
from mpa_corpus import storage

#: The protocol version this host speaks. A plugin declares which one it was
#: written against; a mismatch in the MAJOR is a refusal, because that is what
#: a major means. Minor differences are the plugin's problem to be compatible
#: with, not the host's to guess about.
CONTRACT = "1.0"

#: The major version of the UI contract this host offers a plugin's browser
#: module: which libraries the import map names, what a `PluginHost` carries,
#: what `register()` may return. A plugin declares the major it was written
#: against and a mismatch is refused VISIBLY — a UI module built against a
#: different host does not fail at import, it fails later and partially, as a
#: viewer that renders nothing or a callback that is not there.
#:
#: **2** (2026-08-23): a viewer is handed one prop, `view`, carrying the file,
#: where to go, what to paint, whether it owns the keyboard and where a quote
#: goes — per MOUNT, because the workbench column and the admin preview are not
#: the same surface. `contentUrl` learned `rendition`. A module may ship files
#: beside itself. Together: what a contributed viewer needs to be a reader
#: rather than a demonstration that one could exist. See `js/plugin-sdk`.
#:
#: **2.1** (2026-08-24) added `PluginContribution.embeds`, **2.2** (2026-09-01)
#: `ViewerContext.dragQuote` — quoting a passage by DRAGGING it, which a
#: browser lets a person try whether the viewer serves it or not. Both
#: additive: what moves is what a module may READ off `host.uiSdk` to light a
#: contribution up, never what the host demands of it. **2.3** (2026-09-26)
#: `PluginFocus.passages`: the sentences a clicked claim rests on, painted
#: instead of the search words where the viewer finds them. **2.4**
#: (2026-10-24) `contentUrl({rendition, make})`: a rendition no step has made
#: yet, made for the viewer by the plugin that claims the file
#: (`presentation.renditions`, `maker_of`).
#: **2.5** (2026-11-06) `host.apiUrl(path)`: the host may be served under a
#: path, and an address a module writes into an `<img src>` itself is placed
#: under it there.
#: **3.0** (2026-12-21) drops `host.desktop`: there is no desktop shell any
#: more. A module that never touched it loads once its manifest says 3.
UI_SDK = "3.0"

#: Separates a plugin id from the name it declared. A colon rather than a dot:
#: the built-in kinds are dotted (`vision.describe`), so this reads at a glance
#: as "not one of ours".
_log = logging.getLogger(__name__)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


KIND_SEP = ":"

#: Extension → media type, for the files a plugin's UI ships BESIDE its module:
#: a worker, a WASM decoder, a font, a sprite. One file was enough while a
#: viewer was a list; a viewer that decodes a format needs a second thread, and
#: a second thread is a second file.
#:
#: An allow-list because these bytes are served from the HOST's origin. Not
#: because the module is untrusted — it already runs in the host's page — but
#: because the mistakes this catches are accidents: a build that sweeps its
#: whole source tree into the output, an `.env` beside a font, an `index.html`
#: that turns an asset directory into a second application at our address.
#:
#: The same list lives at the other end (`mpa_plugin_sdk.ui_assets`), repeated
#: rather than shared because a host must not import the plugin SDK and a
#: plugin must not import the engine. `test_plugin_ui_assets.py` holds the two
#: against each other, the way the import map and `SHARED_EXTERNALS` are held.
UI_ASSET_MEDIA = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".wasm": "application/wasm",
    ".map": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".bcmap": "application/octet-stream",
    ".pfb": "application/octet-stream",
    ".txt": "text/plain; charset=utf-8",
}


def ui_asset_media(name: str) -> str | None:
    """What a UI asset of this name is served as, None for a kind not served."""
    _, _, suffix = str(name or "").rpartition(".")
    return UI_ASSET_MEDIA.get(f".{suffix.lower()}") if suffix else None


class SliceCut(RuntimeError):
    """A slice the plugin did not finish answering — gone quiet past the
    budget, ended without an answer, or said it failed — with the result
    lines it had sent for the items it did finish (`results`).

    Those are good results and are written: the slice still fails for the
    items without one, which go back unrun and uncharged. Before, a slice
    given up on lost every result in it, and the one file that kept the
    plugin silent came back in the next slice with thirty-one others to take
    down again.

    `died` says the connection broke rather than went quiet: the plugin's
    process ended under the slice (an out-of-memory kill, a native crash).
    That is what lets the host find the one item that ends a process every
    time it is worked on (`executors.remote`).

    `stalled` says the plugin kept talking but nothing moved for longer than
    the host waits for that (`MPA_PLUGIN_STALL`): no item settled, no count
    advanced, only notes that it was waiting or computing. `computing` names
    the items the last such note said were burning CPU — the ones the stall
    can be laid at; an item that was only waiting is not."""

    def __init__(self, message: str, results: list | None = None,
                 died: bool = False, stalled: bool = False,
                 computing: list[int] | None = None) -> None:
        super().__init__(message)
        self.results = list(results or [])
        self.died = died
        self.stalled = stalled
        self.computing = [int(i) for i in computing or ()]


class ManifestError(ValueError):
    """A manifest the host will not accept, with the reason in the message.

    Always a refusal with a stated cause, never a silent disable — a plugin
    that is quietly not there looks exactly like a plugin that is there and
    does nothing."""


@dataclass(frozen=True)
class Requirement:
    id: str
    contract: str = CONTRACT


@dataclass(frozen=True)
class Manifest:
    id: str
    version: str
    contract: str
    name: dict[str, str] = field(default_factory=dict)
    requires: tuple[Requirement, ...] = ()
    #: Node kinds, in the shape `nodes.schema_json()` serves — the same shape
    #: the editor's inspector already reads, so a plugin's node needs no second
    #: description of itself.
    nodes: tuple[dict, ...] = ()
    #: Content types, in the shape `content.json()` serves.
    content_types: tuple[dict, ...] = ()
    #: The storage block, if this plugin holds bytes. `accepts` is the
    #: declarative placement policy — content types, size bounds, path
    #: patterns, a priority — so the host routes a new file WITHOUT a round
    #: trip and a placement can be explained from the manifest alone.
    storage: dict = field(default_factory=dict)
    #: The browser module this plugin contributes, if any: `{module, styles,
    #: ui_sdk}`. Paths, not URLs — the host proxies them under its own origin,
    #: so the browser never talks to a plugin directly and a third party is
    #: exactly as (un)privileged as a first-party one.
    ui: dict = field(default_factory=dict)
    #: Content types this plugin can DRAW on demand — a page image, a figure
    #: crop. Declared so a viewer can lay out the slot before the first byte
    #: arrives, rather than discovering a 404 where a picture should be.
    media: tuple[dict, ...] = ()
    #: Whole-file renditions this plugin makes when a VIEWER asks, not only in a
    #: run: `{kind, media_type, of}`, `of` being media types of files it claims.
    #: A Word 97–2003 file the browser cannot draw is converted for the reader
    #: instead of waiting for the analysis to reach it.
    renditions: tuple[dict, ...] = ()
    #: What this plugin claims to present: content type, extensions, and a
    #: sanitised icon. This is how a file in the tree gets an icon that is not
    #: the generic one without the host knowing what a `.dxf` is.
    file_types: tuple[dict, ...] = ()
    #: Whether this plugin answers `GET /ready`. A plugin that does not is not
    #: assumed broken and is not asked — the flag exists so the host knows
    #: there is an answer to fetch, not so it can grade plugins on having one.
    readiness: bool = False
    #: Facts this plugin's nodes can state about a file, in the shape
    #: `fields.json()` serves. A field is namespaced like everything else
    #: (`pdf/page_count`), so two plugins cannot claim the same fact, and it
    #: carries its own icon and label — which is what lets a derived value
    #: appear in the filter surface without the host learning what it means.
    fields: tuple[dict, ...] = ()
    #: Everything else the manifest carried. Kept verbatim rather than dropped:
    #: stage 4 and 5 read `storage` and `presentation` out of it, and a host
    #: that discards what it does not yet understand makes those stages a
    #: protocol change instead of a read.
    raw: dict = field(default_factory=dict)

    @property
    def origin(self) -> str:
        """What goes into the fingerprint: `pdf@2026-08-19.1`."""
        return f"{self.id}@{self.version}"


def digest(raw: dict) -> str:
    """A stable fingerprint of a manifest's CONTENT.

    Canonical JSON, so key order and whitespace cannot make two identical
    manifests look different — the comparison is about what the plugin
    contributes, not how it serialised it."""
    payload = json.dumps(raw, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _major(version: str) -> str:
    return (version or "").split(".")[0]


def parse(raw: dict, expect_id: str | None = None) -> Manifest:
    """Read a manifest, refusing anything that would make a bad fingerprint.

    `expect_id` is the id the DEPLOYMENT registered this address under. A
    plugin answering with a different id is refused rather than believed: the
    deployment decides what a plugin is called, or a plugin could rename itself
    into another one's contributions."""
    if not isinstance(raw, dict):
        raise ManifestError("manifest is not an object")

    plugin_id = _checked_id(raw, expect_id)
    version = _checked_version(raw, plugin_id)
    contract = _checked_contract(raw, plugin_id)
    requires = _requirements(raw, plugin_id)

    analysis = raw.get("analysis") or {}
    presentation = raw.get("presentation") or {}
    store = _checked_storage(raw, plugin_id)
    file_types = _file_types(plugin_id, presentation.get("file_types") or (),
                             presentation.get("content_types") or ())
    return Manifest(
        id=plugin_id,
        version=version,
        contract=contract,
        name={str(k): str(v) for k, v in (raw.get("name") or {}).items()},
        requires=tuple(requires),
        nodes=tuple(analysis.get("nodes") or ()),
        content_types=tuple(presentation.get("content_types") or ()),
        media=_media(plugin_id, presentation.get("media") or ()),
        ui=_ui(plugin_id, presentation.get("ui") or {}),
        file_types=file_types,
        renditions=_renditions(plugin_id, presentation.get("renditions") or (),
                               file_types),
        fields=_fields(plugin_id, analysis.get("fields") or ()),
        readiness=bool(raw.get("readiness")),
        storage=dict(store),
        raw=raw,
    )


def _checked_id(raw: dict, expect_id: str | None) -> str:
    """The manifest's id, refused when absent, renamed, or able to pass for
    a separator or the engine's own namespace."""
    plugin_id = str(raw.get("id") or "").strip()
    if not plugin_id:
        raise ManifestError("manifest has no id")
    if expect_id is not None and plugin_id != expect_id:
        raise ManifestError(
            f"manifest calls itself {plugin_id!r} but the deployment registered "
            f"this address as {expect_id!r}")
    if KIND_SEP in plugin_id or "/" in plugin_id or "@" in plugin_id:
        raise ManifestError(
            f"plugin id {plugin_id!r} may not contain {KIND_SEP!r}, '/' or '@'"
            " — those separate a plugin from what it contributes")
    if plugin_id == content.ENGINE:
        raise ManifestError(
            f"plugin id {plugin_id!r} is the engine's own namespace — a plugin"
            f" called {content.ENGINE!r} would contribute {content.PAGE!r} and"
            " mean a different thing by it, and everything that decides who"
            " owns a type decides it from the prefix")
    return plugin_id


def _checked_version(raw: dict, plugin_id: str) -> str:
    version = str(raw.get("version") or "").strip()
    if not version:
        raise ManifestError(f"{plugin_id}: manifest has no version — the version"
                            " enters every step fingerprint and cannot be absent")
    return version


def _checked_contract(raw: dict, plugin_id: str) -> str:
    contract = str(raw.get("contract") or "").strip()
    if not contract:
        raise ManifestError(f"{plugin_id}: manifest declares no contract version")
    if _major(contract) != _major(CONTRACT):
        raise ManifestError(
            f"{plugin_id}: speaks contract {contract}, this host speaks "
            f"{CONTRACT} — a different major is not a difference either side "
            f"can paper over")
    return contract


def _requirements(raw: dict, plugin_id: str) -> list[Requirement]:
    requires = []
    for entry in raw.get("requires") or ():
        if isinstance(entry, str):
            requires.append(Requirement(id=entry))
            continue
        if not isinstance(entry, dict) or not entry.get("id"):
            raise ManifestError(f"{plugin_id}: malformed `requires` entry: {entry!r}")
        requires.append(Requirement(id=str(entry["id"]),
                                    contract=str(entry.get("contract") or CONTRACT)))
    return requires


def _checked_storage(raw: dict, plugin_id: str) -> dict:
    store = raw.get("storage") or {}
    if store and not isinstance(store, dict):
        raise ManifestError(f"{plugin_id}: `storage` is not an object")
    for rule in store.get("accepts") or ():
        if not isinstance(rule, dict):
            raise ManifestError(f"{plugin_id}: malformed `accepts` rule: {rule!r}")
        if "priority" in rule:
            try:
                int(rule["priority"])
            except (TypeError, ValueError):
                raise ManifestError(
                    f"{plugin_id}: `accepts` priority {rule['priority']!r} is not"
                    f" a number — the priority is what decides between two"
                    f" providers that both want a file") from None
    return store


def _media(plugin_id: str, entries) -> tuple[dict, ...]:
    """What a plugin says it can draw, namespaced by the host like everything
    else. A bare id here and a full one in the manifest the host serves: a
    plugin naming `mpa/page` could otherwise claim to render the pages of every
    report, and a viewer would ask it to."""
    out = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("content_type"):
            raise ManifestError(
                f"{plugin_id}: malformed `presentation.media` entry: {entry!r}")
        declared = str(entry["content_type"]).strip()
        if "/" in declared and not content.contributed(declared):
            raise ManifestError(
                f"{plugin_id}: `media` names {declared!r} — a plugin renders its"
                f" OWN types, and the host prefixes the namespace")
        # A type the engine has given up producing is drawn by whoever produces
        # it, and that is the same plugin: it made the item, it knows what a
        # picture of one looks like.
        full = declared if "/" in declared else f"{plugin_id}/{declared}"
        out.append({"content_type": full,
                    "media_type": str(entry.get("media_type") or "image/png")})
    return tuple(out)


#: What a rendition may be called — the content door's own rule for `kind`.
_RENDITION_KIND = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")


def _renditions(plugin_id: str, entries, file_types) -> tuple[dict, ...]:
    """What a plugin says it makes of a whole file on request, checked.

    Of files it CLAIMS, and nothing else: the host asks the claimant of a file
    and no one else, so an entry naming another plugin's file type could never
    be asked — and a manifest saying it could is a manifest that is wrong."""
    claimed = {str(f.get("content_type") or "").lower() for f in file_types}
    out = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ManifestError(
                f"{plugin_id}: malformed `presentation.renditions` entry: {entry!r}")
        kind = str(entry.get("kind") or "")
        if not _RENDITION_KIND.match(kind):
            raise ManifestError(
                f"{plugin_id}: rendition kind {kind!r} — lowercase letters,"
                f" digits, `_` and `-`, as the content door reads it")
        of = tuple(str(m).strip().lower() for m in (entry.get("of") or ()))
        if not of or not all(m in claimed for m in of):
            raise ManifestError(
                f"{plugin_id}: rendition {kind!r} is made of {list(of)!r} — a"
                f" plugin makes renditions of the files it claims (`file_types`)")
        out.append({"kind": kind,
                    "media_type": str(entry.get("media_type")
                                      or "application/octet-stream"),
                    "of": of})
    return tuple(out)


def _ui(plugin_id: str, block: dict) -> dict:
    """The browser module a plugin contributes, checked.

    Two refusals, both about failures that would otherwise be partial and
    late. A `ui_sdk` major this host does not speak means a module written
    against a different `PluginHost`: it imports fine and then asks for
    something that is not there, which reads as a broken plugin rather than an
    incompatible one. And a `module` that is an absolute URL would put a third
    party's origin into the page — the host proxies the module precisely so
    the browser has one origin, one cache and one place where a request for
    plugin code is decided."""
    if not block:
        return {}
    if not isinstance(block, dict):
        raise ManifestError(f"{plugin_id}: `presentation.ui` is not an object")
    module = str(block.get("module") or "").strip()
    if not module:
        raise ManifestError(
            f"{plugin_id}: `presentation.ui` declares no module — a ui block"
            f" with nothing to load is a plugin the interface would list and"
            f" then fail to open")
    sdk = str(block.get("ui_sdk") or "").strip()
    if not sdk:
        raise ManifestError(
            f"{plugin_id}: `presentation.ui` declares no ui_sdk version")
    if _major(sdk) != _major(UI_SDK):
        raise ManifestError(
            f"{plugin_id}: its browser module is written against ui_sdk {sdk},"
            f" this host offers {UI_SDK}")
    out = {"module": _ui_path(plugin_id, module, "module"), "ui_sdk": sdk}
    styles = str(block.get("styles") or "").strip()
    if styles:
        out["styles"] = _ui_path(plugin_id, styles, "styles")
    # A flag and not a path. What the host fetches is `/ui/<name>` on the
    # plugin, and the name comes from the module at runtime — which is the
    # point: the bundle addresses its own worker relative to `import.meta.url`
    # and never learns where it is mounted or under which id this deployment
    # registered it.
    if block.get("assets"):
        out["assets"] = True
    return out


def _ui_path(plugin_id: str, value: str, field_name: str) -> str:
    if "://" in value or value.startswith("//"):
        raise ManifestError(
            f"{plugin_id}: `presentation.ui.{field_name}` is {value!r} — it has"
            f" to be a path on the plugin, which the host fetches and serves"
            f" under its own origin, not a URL the browser goes to")
    return "/" + value.lstrip("/")


def _fields(plugin_id: str, entries) -> tuple[dict, ...]:
    """What a plugin's nodes may state about a file, checked and namespaced.

    Refused rather than coerced: a field type the inspector cannot render, or
    a field claiming a `column` on `files`. The columns are the host's — a
    plugin writing into one would be writing into the search ladder, which is
    exactly the kind of reach the namespace exists to prevent."""
    from mpa_corpus import svg

    out = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("id"):
            raise ManifestError(f"{plugin_id}: malformed `fields` entry: {entry!r}")
        declared = str(entry["id"]).strip()
        if "/" in declared:
            raise ManifestError(
                f"{plugin_id}: `fields` names {declared!r} — a plugin states its"
                f" OWN facts, and the host prefixes the namespace")
        kind = str(entry.get("type") or "string")
        if kind not in fields.FIELD_TYPES:
            raise ManifestError(
                f"{plugin_id}: field {declared!r} is of type {kind!r}, which"
                f" this host cannot render")
        if entry.get("column"):
            raise ManifestError(
                f"{plugin_id}: field {declared!r} claims the column"
                f" {entry['column']!r} — the columns on `files` are the host's")
        clean = {"id": f"{plugin_id}/{declared}", "type": kind,
                 "facet": bool(entry.get("facet")),
                 "vocabulary": str(entry.get("vocabulary") or ""),
                 "name": {str(k): str(v) for k, v in (entry.get("name") or {}).items()}}
        if entry.get("icon"):
            try:
                clean["icon"] = svg.sanitize(str(entry["icon"]))
            except svg.IconError as exc:
                raise ManifestError(
                    f"{plugin_id}: the icon for field {declared} is refused —"
                    f" {exc}") from None
        out.append(clean)
    return tuple(out)


def _file_types(plugin_id: str, entries, own_types=()) -> tuple[dict, ...]:
    """What a plugin presents, with its icon already made safe.

    Sanitising here rather than at render time is deliberate: it happens once,
    at the moment the manifest is believed, and what is stored is what will be
    put in the page. An icon sanitised on the way out would be sanitised by
    whichever route happened to serve it, and one route would eventually
    forget."""
    from mpa_corpus import svg

    out = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ManifestError(f"{plugin_id}: malformed `file_types` entry:"
                                f" {entry!r}")
        media = str(entry.get("content_type") or "").strip()
        if not media:
            raise ManifestError(
                f"{plugin_id}: a `file_types` entry names no content_type —"
                f" there is nothing for it to be the icon of")
        clean = dict(entry)
        clean["content_type"] = media
        clean["extensions"] = tuple(
            "." + str(e).lstrip(".").lower() for e in (entry.get("extensions") or ()))
        divides = str(entry.get("subdivides") or "").strip()
        if divides:
            clean["subdivides"] = _subdivision(plugin_id, media, divides, own_types)
        icon = entry.get("icon")
        if icon:
            try:
                clean["icon"] = svg.sanitize(str(icon))
            except svg.IconError as exc:
                raise ManifestError(
                    f"{plugin_id}: the icon for {media} is refused — {exc}") from None
        out.append(clean)
    return tuple(out)


def _subdivision(plugin_id: str, media: str, declared: str, own_types) -> str:
    """What a file of this media type is divided into — checked, not believed.

    Two things are refused, and both are refused HERE rather than at the moment
    a file would be divided, because a manifest is read once and a corpus is
    divided ten thousand times:

      * a type this plugin did not declare. `subdivides` names the plugin's own
        type, bare, the way every type reference in a manifest does. Allowing a
        full id would let a plugin claim that ITS files are divided into
        somebody else's parts, and the two would then disagree about who
        produces them.
      * a type that is not a subdivision. A part hangs directly off the file
        (`content.is_part`); a type whose parent is another of the plugin's own
        is a part of a part, and a file divided into those has no first level.

    ONE exception, and the engine states it rather than the plugin: a type
    marked `content.ContentType.contributed` is one the engine keeps the rows
    for and does not produce. There is exactly one — `mpa/page`, whose ids are
    in citations handed out years ago — and naming it here is how the producer
    of the corpus's reports became a plugin without a single row moving. It is
    written out in full, because it is not this plugin's own name to shorten.
    """
    if "/" in declared:
        belongs_to = content.contributed(declared)
        if not belongs_to:
            raise ManifestError(
                f"{plugin_id}: `{media}` says it is divided into {declared!r} —"
                f" a plugin names its OWN type here, bare, and the host"
                f" prefixes the namespace. Only a type the engine has given up"
                f" producing may be named in full, and {declared!r} is not one")
        if belongs_to != media:
            raise ManifestError(
                f"{plugin_id}: `{media}` says it is divided into {declared!r},"
                f" which is what a {belongs_to} divides into — the engine gave"
                f" up MAKING that type, not what it means, and its rows are"
                f" what every citation of this corpus points at")
        return declared
    by_id = {str(t.get("id") or ""): t for t in own_types if isinstance(t, dict)}
    entry = by_id.get(declared)
    if entry is None:
        raise ManifestError(
            f"{plugin_id}: `{media}` says it is divided into {declared!r}, which"
            f" this manifest does not declare — a plugin names its OWN type here")
    parent = str(entry.get("parent") or "")
    if parent not in ("", content.FILE):
        raise ManifestError(
            f"{plugin_id}: `{media}` says it is divided into {declared!r}, whose"
            f" parent is {parent!r} — a subdivision hangs off the file itself,"
            f" and a part of a part cannot be a file's first level")
    return f"{plugin_id}/{declared}"


def produces(part_type: str) -> str:
    """The node kind that makes items of this type, empty for none.

    The inverse of a node's `output_type`, and the question a graph has to ask
    when it wants a divider without naming one: "who makes pages here" has an
    answer only because some manifest said so. Read out of the node catalogue
    rather than the manifests, so a kind whose plugin is momentarily
    unreachable still answers from what was cached."""
    from mpa_corpus import nodes as node_types

    for kind, nt in sorted(node_types.NODE_TYPES.items()):
        if nt.plugin and nt.output_type == part_type:
            return kind
    return ""


def owner_of_type(type_id: str) -> str:
    """Which plugin answers for items of this type — empty for none.

    Almost always the namespace: `pdf/figure` is `pdf`'s. The exception is a
    type the engine keeps the rows of and no longer produces
    (`content.ContentType.contributed`), whose id says `mpa` and whose owner is
    whoever claims the kind of file it divides. `mpa/page` is the one, and
    without this every host path that asked "who draws this" by splitting the
    id would answer `mpa` — a plugin that does not exist — for every page of
    every report in the corpus.
    """
    owner = content.owner_of(type_id)
    if owner:
        return owner if owner in _ENABLED else ""
    media = content.contributed(type_id)
    return claimant_of(media, "") if media else ""


def subdivides(media_type: str, extension: str = "") -> str:
    """What a file of this kind is divided into, empty for one nobody divides.

    Asked the same way `claimant_of` is — media type first, because that is
    what the corpus RECORDED, extension second for a file nobody sniffed.

    There used to be a dictionary above this function, `BUILTIN_SUBDIVISIONS`,
    holding one entry: a PDF is divided into `mpa/page`. It was true, and that
    was the problem — it was a fact about a thread nobody had declared. The
    index thread read every PDF at import and wrote its pages, so the engine
    had to state, beside the contract, something the contract could not see;
    `graph.validate` could not refuse a graph that collided with a producer
    that was not a node, and the entry took the one subdivision slot for
    `application/pdf` and locked the PDF plugin out of the file type it exists
    for.

    Both halves are gone with the thread (2026-08-24). The engine divides
    nothing, `mpa/page` is a type it keeps the rows for and does not produce
    (`content.ContentType.contributed`), and this question has one source: the
    manifests. `declared_subdivision` is kept as its own name because two
    callers ask a subtly different question and used to get a different answer;
    they now get the same one, and the name says which question was asked.
    """
    return declared_subdivision(media_type, extension)


def subdivided_types() -> list[tuple[str, str]]:
    """Every kind of file some enabled plugin divides, as `(media type, part
    type)` — one entry per declared file type, sorted.

    The question the seed graph asks. It used to name `application/pdf` twice,
    which made the DEFAULT pipeline of every deployment a PDF pipeline: a host
    with only a spreadsheet plugin got a graph with no divider and a row of
    steps hanging off nothing, and nowhere did that say so. There is nothing
    special about the format the first plugin happened to claim, and this is
    the list that says so.
    """
    out: list[tuple[str, str]] = []
    for manifest in _ENABLED.values():
        for entry in manifest.file_types:
            divides = entry.get("subdivides")
            media = str(entry.get("content_type") or "").strip().lower()
            if divides and media:
                out.append((media, divides))
    return sorted(set(out))


def declared_subdivision(media_type: str, extension: str = "") -> str:
    """What the MANIFESTS say. Identical to `subdivides` since the engine
    stopped dividing files of its own accord — see there."""
    media = (media_type or "").strip().lower()
    suffix = (extension or "").strip().lower()
    if suffix and not suffix.startswith("."):
        suffix = "." + suffix
    by_extension = ""
    for manifest in _ENABLED.values():
        for entry in manifest.file_types:
            divides = entry.get("subdivides")
            if not divides:
                continue
            if media and str(entry.get("content_type") or "").lower() == media:
                return divides
            if suffix and suffix in (entry.get("extensions") or ()):
                by_extension = by_extension or divides
    return by_extension


# --- the dependency graph -----------------------------------------------------

def resolve(manifests: dict[str, Manifest]) -> list[str]:
    """Enable order for a set of manifests, or raise saying why not.

    Refuses a missing dependency, a contract-major mismatch between what a
    plugin requires and what its dependency speaks, and a cycle. All three with
    a stated reason: a plugin that is quietly not enabled is the worst outcome,
    because the pipeline it contributed to simply stops making progress and
    nothing anywhere says why.
    """
    for manifest in manifests.values():
        for req in manifest.requires:
            other = manifests.get(req.id)
            if other is None:
                raise ManifestError(
                    f"{manifest.id} requires {req.id}, which is not registered "
                    f"in this deployment")
            if _major(req.contract) != _major(other.contract):
                raise ManifestError(
                    f"{manifest.id} requires {req.id} at contract "
                    f"{req.contract}, but {req.id} speaks {other.contract}")

    order: list[str] = []
    state: dict[str, int] = {}          # 0 = visiting, 1 = done
    path: list[str] = []

    def visit(plugin_id: str) -> None:
        mark = state.get(plugin_id)
        if mark == 1:
            return
        if mark == 0:
            cycle = path[path.index(plugin_id):] + [plugin_id]
            raise ManifestError("plugins require each other in a cycle: "
                                + " -> ".join(cycle))
        state[plugin_id] = 0
        path.append(plugin_id)
        for req in sorted(manifests[plugin_id].requires, key=lambda r: r.id):
            visit(req.id)
        path.pop()
        state[plugin_id] = 1
        order.append(plugin_id)

    for plugin_id in sorted(manifests):
        visit(plugin_id)
    return order


# --- turning a manifest into registry entries ---------------------------------

_ENABLED: dict[str, Manifest] = {}


def enabled() -> dict[str, Manifest]:
    return dict(_ENABLED)


def claimant_of(media_type: str, extension: str) -> str:
    """The plugin that CLAIMS a file of this kind, empty for one nobody claims.

    The manifests already carry the answer — a `file_types` entry names a media
    type and the extensions that go with it — so a graph that wants "route the
    pictures this way" can say `plugin == image` instead of listing five media
    types that have to be kept in step with the plugin by hand.

    The media type is asked first because it is what the corpus RECORDED about
    the file; the extension is the fallback for a file whose type nobody sniffed
    (`application/octet-stream` is the usual shape of that). Both, and not one:
    a name can lie and a recorded type can be missing, and neither being able
    to answer is the honest empty string rather than a guess.
    """
    media = (media_type or "").strip().lower()
    suffix = (extension or "").strip().lower()
    if suffix and not suffix.startswith("."):
        suffix = "." + suffix
    by_extension = ""
    for plugin_id, manifest in _ENABLED.items():
        for entry in manifest.file_types:
            if media and str(entry.get("content_type") or "").lower() == media:
                return plugin_id
            if suffix and suffix in (entry.get("extensions") or ()):
                by_extension = by_extension or plugin_id
    return by_extension


def maker_of(kind: str, media_type: str, extension: str) -> tuple[str, dict] | None:
    """Who makes rendition `kind` of this file when a viewer asks, and what it
    declared — None where nobody does.

    The claimant and only the claimant (`claimant_of`), asked by the file's
    type as that plugin knows it: the recorded media type where the plugin
    claims it, else the type it declared for the extension — a `.doc` sent as
    `application/octet-stream` is still a Word 97–2003 file."""
    plugin_id = claimant_of(media_type, extension)
    manifest = _ENABLED.get(plugin_id)
    if manifest is None:
        return None
    media = (media_type or "").strip().lower()
    suffix = (extension or "").strip().lower()
    if suffix and not suffix.startswith("."):
        suffix = "." + suffix
    types = {str(f.get("content_type") or "").lower(): f for f in manifest.file_types}
    if media not in types:
        media = next((t for t, f in types.items()
                      if suffix and suffix in (f.get("extensions") or ())), "")
    for entry in manifest.renditions:
        if entry["kind"] == kind and media in entry["of"]:
            return plugin_id, entry
    return None


def declared_media_type(extension: str) -> str:
    """The media type some enabled plugin declared for this extension, empty
    for one nobody claims.

    The upload door asks it. A browser's drag-and-drop, a `curl -T` and a
    departmental share send three different headers for the same file, so the
    NAME has to be able to overrule the header — and until 2026-08-24 the one
    extension that could was `.pdf`, spelled into the route with the media type
    it should mean. That made the door know one format, in a host whose whole
    point is that it knows none: a `.docx` uploaded by drag-and-drop arrived as
    `application/octet-stream` and was refused by a claimant check that would
    have accepted it under its real type.

    An extension two plugins claim answers with neither. That is a deployment
    to fix rather than a coin to flip, and the header still decides — which is
    exactly what happened before any of them existed.
    """
    suffix = (extension or "").strip().lower()
    if not suffix:
        return ""
    if not suffix.startswith("."):
        suffix = "." + suffix
    found = set()
    for manifest in _ENABLED.values():
        for entry in manifest.file_types:
            media = str(entry.get("content_type") or "").strip().lower()
            if media and suffix in (entry.get("extensions") or ()):
                found.add(media)
    return found.pop() if len(found) == 1 else ""


def declared_extensions(media_type: str) -> list[str]:
    """The extensions enabled plugins declared for this media type, sorted —
    the other direction of `declared_media_type`.

    What a person calls a kind of file is usually its extension and not its
    media type: nobody says `vnd.openxmlformats-officedocument.wordprocessingml
    .document`, everybody says docx."""
    media = (media_type or "").strip().lower()
    found = set()
    for manifest in _ENABLED.values():
        for entry in manifest.file_types:
            if str(entry.get("content_type") or "").strip().lower() == media:
                found.update(str(e).lower() for e in entry.get("extensions") or ())
    return sorted(found)


def owner_of_kind(kind: str) -> str:
    """Which ENABLED plugin contributed this node kind — empty for a built-in
    one, and empty for a namespace no enabled plugin answers to.

    The counterpart of `owner_of_type` for the other half of a manifest, and
    the question a host asks before it lets a plugin act as one of its own
    steps: the namespace here was written by the HOST when it enabled the
    manifest, so this compares what the deployment decided rather than what a
    caller claims about itself."""
    plugin_id = kind.split(KIND_SEP, 1)[0] if KIND_SEP in kind else ""
    return plugin_id if plugin_id in _ENABLED else ""


#: What each plugin last said it can do — live state, deliberately not stored.
#:
#: A capability report is true at the moment it was made and says nothing about
#: any other moment: the mount that was there is what went away. Writing it to
#: the `plugins` table would make a restart serve a year-old answer with the
#: same confidence as a fresh one, which is exactly the failure the report
#: exists to prevent.
_READINESS: dict[str, dict] = {}


def capability_id(plugin_id: str, declared: str) -> str:
    """A plugin's capability, under the host's namespace.

    One function because two halves have to meet on the answer: a node names
    what it needs (`Plugin.node(requires=…)`) and a report says whether it is
    there (`@Plugin.readiness`), and they are written months apart by someone
    who never sees the host's prefix. Spelled twice, they would agree until the
    day one of them did not, and the symptom would be a step that never runs
    with a status page that says everything is fine."""
    return f"{plugin_id}/{declared.lstrip('/')}"


def node_kind_id(plugin_id: str, declared: str) -> str:
    """A plugin's node kind, under the host's namespace.

    The same "one function because two halves have to meet on the answer" as
    `capability_id`, and it was learned the same way. The host DISPATCHES a
    step under the plugin's own name — `executors.remote.declared_kind` strips
    the prefix, because a plugin should not have to recognise a name it did not
    choose — and the plugin then names that step back when it comes through the
    model door. Both ends were spelling the namespace separately, so the door
    looked up a name the catalogue only holds prefixed and answered 404 to
    every call `step.chat()` ever made.

    A kind that already carries a separator is left alone: it is either already
    qualified, or it belongs to somebody else and `owner_of_kind` is about to
    say so."""
    declared = (declared or "").strip()
    if not plugin_id or not declared or KIND_SEP in declared:
        return declared
    return f"{plugin_id}{KIND_SEP}{declared}"


def set_readiness(plugin_id: str, report: dict | None) -> None:
    """Record what a plugin answered — or that it could not be asked.

    `None` clears it back to "nobody has asked", which is a THIRD state and
    must not read as "ready". A plugin nobody has asked and a plugin that says
    it is fine are different situations and the difference is what a status
    page is for.

    What the report says also becomes the answer the SCHEDULER gets for a node
    that named one of these capabilities (`capabilities`, `NodeType.requires`).
    Registered rather than looked up, so that "is this step runnable here" is
    one question with one door however the answer was obtained — the engine
    probes its own machine, a plugin reports on its own, and the loop asking
    knows about neither."""
    for entry in (_READINESS.get(plugin_id) or {}).get("capabilities", ()):
        capabilities.unregister(entry["id"])
    if report is None:
        _READINESS.pop(plugin_id, None)
        return
    entries = [e for e in (report.get("capabilities") or ())
               if isinstance(e, dict) and e.get("id")]
    _READINESS[plugin_id] = {
        "ready": bool(report.get("ready", True)),
        "asked_at": report.get("asked_at") or "",
        "capabilities": [
            {"id": capability_id(plugin_id, str(e["id"])),
             "ok": bool(e.get("ok")),
             "detail": str(e.get("detail") or "")[:300]}
            for e in entries],
    }
    for entry in _READINESS[plugin_id]["capabilities"]:
        capabilities.register(entry["id"], lambda ok=entry["ok"]: ok)


#: How long a capability report is believed before it is fetched again. Short,
#: because the interesting cases change while the process runs; not zero,
#: because a status page must not turn one page load into one HTTP call per
#: plugin per refresh, and the scheduler asks on every tick.
READY_TTL = 30.0

_ready_checked: dict[str, float] = {}


def refresh_readiness(force: bool = False) -> None:
    """Ask every plugin that says it has an answer, at most every `READY_TTL`.

    Pull and not push: a plugin cannot be trusted to tell the host when it
    stops being able to do something — the case that matters most is the one
    where it has just lost the thing it would have used to say so.

    A plugin that cannot be reached, answers rubbish, or raises is recorded as
    "could not be asked" rather than as "not ready". Those are different, and
    conflating them would make every restart look like a broken deployment.

    Here rather than in the host because the SCHEDULER is now a caller: a node
    that named a capability of its plugin (`NodeType.requires`) is held back
    while that plugin says the capability is missing, and a report nobody ever
    fetched would mean the hold never happened. It was the status route's job
    alone, which is to say it only happened while somebody had the page open.
    """
    now = time.monotonic()
    transport = runtime.plugins()
    if transport is None:
        return
    for plugin_id, manifest in enabled().items():
        if not manifest.readiness:
            continue
        if not force and now - _ready_checked.get(plugin_id, 0.0) < READY_TTL:
            continue
        _ready_checked[plugin_id] = now
        try:
            report = transport.ready(plugin_id)
        except Exception as exc:      # noqa: BLE001 — every failure alike
            _log.debug("readiness: %s could not be asked — %s", plugin_id, exc)
            set_readiness(plugin_id, None)
            continue
        if not isinstance(report, dict):
            set_readiness(plugin_id, None)
            continue
        set_readiness(plugin_id, {**report, "asked_at": _now()})


def readiness_of(plugin_id: str) -> dict | None:
    """The last report, or None for a plugin nobody has asked."""
    report = _READINESS.get(plugin_id)
    return dict(report) if report else None


def degraded() -> list[dict]:
    """Every capability that is currently NOT there, across all plugins.

    The list a status page shows. What the SCHEDULER consults is not this but
    `capabilities.available`, which `set_readiness` keeps fed: a step is held
    back by the capability its node named, not by the plugin having anything at
    all to complain about."""
    out = []
    for plugin_id in sorted(_READINESS):
        for entry in _READINESS[plugin_id]["capabilities"]:
            if not entry["ok"]:
                out.append({"plugin": plugin_id, **entry})
    return out


def _check_subdivisions(manifest: Manifest) -> None:
    """One kind of file, one subdivision — checked when the SECOND claim
    arrives.

    Two plugins that both divide `application/pdf`, into different types, are
    not a graph the user drew wrong; they are two answers to a question that
    has one. Left ambiguous, `subdivides` would return whichever manifest was
    enabled first, and the corpus would be divided one way or the other
    depending on the order of an environment variable.

    Refused at the door rather than at the first file, and the plugin says so
    in `plugins.reason` — the platform keeps running with the one that was
    already there, which is the same shape as every other reason a plugin does
    not come up."""
    for entry in manifest.file_types:
        divides = entry.get("subdivides")
        if not divides:
            continue
        media = str(entry.get("content_type") or "").lower()
        standing = declared_subdivision(media)
        if standing and standing != divides:
            raise ManifestError(
                f"{manifest.id}: claims a {media} is divided into {divides},"
                f" but another enabled plugin divides one into {standing} — a"
                f" file is subdivided once, and which of the two applied would"
                f" otherwise depend on the order plugins were enabled in")


def enable(manifest: Manifest, transport=None) -> None:
    """Fold a plugin's contributions into the registries.

    Everything it contributes is namespaced by the host, not by the plugin: a
    plugin that could choose its own kind names could claim `vision.describe`
    and take over a built-in step, or claim another plugin's.

    `transport` is needed only for a plugin that holds bytes: its storage
    provider is a thing that makes calls, unlike a node type or a content type,
    which are just declarations. Without one, a storage plugin contributes its
    types and its nodes and simply stores nothing — the same state as a plugin
    that is down, and honest for the same reason."""
    _check_subdivisions(manifest)
    for entry in manifest.content_types:
        content.register(_content_type(manifest, entry))
    for entry in manifest.nodes:
        node_types.NODE_TYPES[_kind(manifest, entry)] = _node_type(manifest, entry)
    for entry in manifest.fields:
        fields.register(fields.Field(
            id=entry["id"], type=entry.get("type") or "string",
            facet=bool(entry.get("facet")),
            vocabulary=entry.get("vocabulary") or "",
            name=dict(entry.get("name") or {}), icon=entry.get("icon") or "",
            plugin=manifest.origin))
    if manifest.storage and transport is not None:
        storage.register(storage.PluginStorage(
            plugin_id=manifest.id,
            rules=list(manifest.storage.get("accepts") or ()),
            transport=transport,
            endpoint=str(manifest.storage.get("endpoint") or "/content"),
            dynamic=bool(manifest.storage.get("placement_endpoint", False)),
        ))
    _ENABLED[manifest.id] = manifest


def disable(plugin_id: str) -> None:
    """Take a plugin's contributions back out — a refresh that found a changed
    manifest, or a plugin removed from the deployment."""
    manifest = _ENABLED.pop(plugin_id, None)
    _READINESS.pop(plugin_id, None)
    if manifest is None:
        return
    prefix = plugin_id + KIND_SEP
    for kind in [k for k in node_types.NODE_TYPES if k.startswith(prefix)]:
        node_types.NODE_TYPES.pop(kind, None)
    for field_id in [f for f in fields.FIELDS if f.startswith(plugin_id + "/")]:
        fields.FIELDS.pop(field_id, None)
    if manifest.storage:
        storage.unregister(plugin_id)
    content.reset()
    for other in _ENABLED.values():
        for entry in other.content_types:
            content.register(_content_type(other, entry))


def reset() -> None:
    """Back to the built-ins alone."""
    for plugin_id in list(_ENABLED):
        disable(plugin_id)
    # Including what was said about plugins that were never enabled: a report
    # is about a process, and there is no process left to be talking about.
    _READINESS.clear()


def _kind(manifest: Manifest, entry: dict) -> str:
    declared = str(entry.get("kind") or "").strip()
    if not declared:
        raise ManifestError(f"{manifest.id}: a node declares no kind")
    if KIND_SEP in declared:
        raise ManifestError(
            f"{manifest.id}: node kind {declared!r} may not contain {KIND_SEP!r}"
            " — the host prefixes the plugin id, the plugin does not")
    return node_kind_id(manifest.id, declared)


def _type_id(manifest: Manifest, declared: str) -> str:
    """A plugin's content type, under the plugin's own namespace."""
    declared = (declared or "").strip()
    if not declared:
        raise ManifestError(f"{manifest.id}: a content type declares no id")
    if "/" in declared:
        raise ManifestError(
            f"{manifest.id}: content type {declared!r} may not contain '/'"
            " — the host prefixes the namespace")
    return f"{manifest.id}/{declared}"


def _resolve_type(manifest: Manifest, declared: str | None) -> str | None:
    """A type reference in a manifest: its own types are bare names, a built-in
    or another plugin's is written out in full."""
    if declared is None or declared == "":
        return None
    if "/" in declared:
        return declared
    return _type_id(manifest, declared)


def _content_type(manifest: Manifest, entry: dict) -> content.ContentType:
    if not isinstance(entry, dict):
        raise ManifestError(f"{manifest.id}: a content type is not an object")
    type_id = _type_id(manifest, str(entry.get("id") or ""))
    return content.ContentType(
        id=type_id,
        parent=_resolve_type(manifest, entry.get("parent")),
        name={str(k): str(v) for k, v in (entry.get("name") or {}).items()},
        # What SEVERAL of them are called — the word that goes beside
        # `files.parts`. Absent falls back to the singular rather than to a
        # plural the host made up: pluralising somebody else's word in
        # somebody else's language is not a rule this side gets to invent.
        name_plural={str(k): str(v)
                     for k, v in (entry.get("name_plural") or {}).items()},
        citable=bool(entry.get("citable", True)),
        indexable=bool(entry.get("indexable", True)),
        locator={str(k): str(v) for k, v in (entry.get("locator") or {}).items()},
        # How a citation into one of these reads. A template over the locator's
        # own fields, because the host will not parse a locator and the plugin
        # may have no browser module to ask.
        label={str(k): str(v) for k, v in (entry.get("label") or {}).items()},
        # Does an item of this type have a picture, and how does the host get
        # it — the facet that puts a plugin's items in front of the platform's
        # own vision steps. Checked against the known ways rather than passed
        # through: an unrecognised value would make `visuals.png` raise once
        # per item, which reads as a broken plugin rather than as a manifest
        # the host declined to believe.
        visual=_visual(manifest, entry.get("visual")),
        # The second question about a picture: is one of these a SUBJECT. Only
        # meaningful beside `visual`, and true unless the manifest says
        # otherwise — a plugin that declares a drawable type almost always
        # wants it described, and the one that does not (a page, drawn in order
        # to be transcribed) has to say so.
        described=bool(entry.get("described", True)),
        # No `target_kind`, no `storage` and no `derived`: a plugin's items
        # live in `items`, record under their own type id, and state into the
        # general tables. The overrides that exist are for the three built-ins
        # that predate the type system, and handing a plugin the ability to
        # set them would let it write into another kind's rows.
    )


#: What a plugin may say about its picture: every way there is, plus saying
#: nothing.
#:
#: Written out here until 2026-08-24, because one way was deliberately NOT on
#: it — `VISUAL_CROP`, "a rectangle on a page of a PDF, stored as a blob and
#: re-cuttable from the source", which was the built-in figure's arrangement
#: and not something a manifest could opt into. That type is a plugin's now and
#: the way is gone, so the two lists say the same thing — and DERIVING it is
#: what keeps them saying it. A way added to the engine and forgotten here
#: would be a way the engine can use and a plugin cannot, which is the exact
#: shape of the thing this file exists to prevent.
_PLUGIN_VISUALS = (content.VISUAL_NONE, *content.VISUAL_WAYS)


def _visual(manifest: Manifest, declared) -> str:
    value = str(declared or "").strip()
    if value not in _PLUGIN_VISUALS:
        raise ManifestError(
            f"{manifest.id}: unknown visual {value!r} — one of "
            + ", ".join(repr(v) for v in _PLUGIN_VISUALS[1:]))
    return value


def _node_type(manifest: Manifest, entry: dict) -> node_types.NodeType:
    if not isinstance(entry, dict):
        raise ManifestError(f"{manifest.id}: a node is not an object")
    kind = _kind(manifest, entry)
    input_type = _resolve_type(manifest, entry.get("input_type"))
    if not input_type:
        raise ManifestError(f"{kind}: declares no input_type")
    group = _node_group(kind, entry)
    params = _node_params(kind, entry)
    produced = _node_output(manifest, kind, entry)
    states_facts = _states_facts(kind, entry, input_type)
    return node_types.NodeType(
        kind=kind,
        group=group,
        input_type=input_type,
        output_type=produced,
        inputs=tuple(str(p) for p in (entry.get("inputs") or ("in",))),
        outputs=tuple(str(p) for p in (entry.get("outputs") or ("out",))),
        params=params,
        model_param=entry.get("model_param") or None,
        # What this step is called and what it does, per locale. Sanitised the
        # way every other string from a manifest is: it reaches a page.
        name={str(k): str(v)[:120] for k, v in (entry.get("name") or {}).items()},
        description={str(k): str(v)[:400]
                     for k, v in (entry.get("description") or {}).items()},
        # A plugin's step settles through `step_results` like every other kind
        # added from here on — the two remaining narrow completion tables are
        # fast paths for built-ins that own one, and a plugin cannot ask for one.
        completion=node_types.C_GENERIC,
        singleton=bool(entry.get("singleton", False)),
        # Item by item by construction: a plugin's step is handed items and
        # answers per item, and the host writes what it answers — the plugin
        # holds no state across items it could share between two slices.
        item_wise=not entry.get("singleton", False),
        # What the contract lets a step read: the address and media type it
        # is told, the bytes and renditions it fetches. Never a name or a
        # path, so a copy of the bytes gets the same answer
        # (`mpa_corpus.copies`).
        answers_the_bytes=True,
        dynamic_outputs=_dynamic_outputs(kind, entry, params),
        reads_source=bool(entry.get("reads_source", False)),
        # What has to be INSTALLED where the plugin runs. Namespaced like
        # every other thing a plugin contributes, and namespaced against the
        # SAME rule the readiness report is (`set_readiness`) — that is what
        # makes the two halves meet: the node names `pdf/tesseract`, the
        # report answers for `pdf/tesseract`, and the scheduler asks
        # `capabilities.available` without knowing what either of them is.
        requires=(capability_id(manifest.id, str(entry["requires"]))
                  if entry.get("requires") else ""),
        # What a plugin may say ABOUT a file — declared, unlike items and text,
        # because `work.attribute_steps` has to find the step by its type
        # before the step has ever run, to know whose word beats whose.
        writes_attributes=states_facts,
        # A plugin does not declare what it writes, because it does not write:
        # the host stores what a step returns. Two things come back, and the
        # second is the asymmetry worth seeing — a step that PRODUCES items has
        # them projected into the passage index there and then
        # (`executors.remote`), with no projection node between. A plugin's
        # pictures are searchable before any `store.*` has looked at them.
        writes=_writes(entry, input_type, produced),
        renditions=tuple(str(r) for r in (entry.get("renditions") or ())),
        # Which ASPECTS this step serves — what a file has to be analysed FOR
        # before it runs at all (`mpa_corpus.aspects`). Namespaced like
        # everything else a plugin contributes, and for the same reason: two
        # plugins are allowed to have an opinion called `figures` and neither
        # may quietly answer for the other.
        #
        # From the MANIFEST and not from a live call, unlike `@plugin.readiness`
        # one field up. Readiness reports about an INSTALLATION and has to be
        # live; what a step is FOR is a property of its code and moves with its
        # version. Asked live it could not be answered while the plugin
        # restarts, and a graph has to be fingerprintable, drawable and
        # schedulable then (see `graph._origin_of`).
        aspects=tuple(
            capability_id(manifest.id, str(a))
            for a in (entry.get("aspects") or ()) if str(a).strip()),
        plugin=manifest.origin,
        # The version of this node's code, which is what its fingerprint
        # carries (`graph._origin_of`). The plugin's when the node names none.
        # A node that names one keeps its key while the plugin's version moves
        # for another node's sake — the plugin's version still has to move
        # with every change to the manifest, because that is what the digest
        # check holds it to, but it no longer re-keys what did not change.
        version=_node_version(kind, entry),
    )


def _node_group(kind: str, entry: dict) -> str:
    group = str(entry.get("group") or "model")
    if group not in node_types.GROUPS:
        raise ManifestError(
            f"{kind}: group {group!r} is not one of {list(node_types.GROUPS)}"
            f" — the palette has no section for it, and the interface no name")
    return group


def _node_params(kind: str, entry: dict) -> dict:
    params = {}
    for name, spec in (entry.get("params") or {}).items():
        if not isinstance(spec, dict):
            raise ManifestError(f"{kind}: parameter {name!r} is not an object")
        param_type = str(spec.get("type") or "string")
        if param_type not in node_types.PARAM_TYPES:
            # Refused rather than tolerated: the inspector falls back to a
            # plain text box for a type it does not know, so a misspelt `model`
            # would give a text field where a model picker belonged and nobody
            # would be told.
            raise ManifestError(
                f"{kind}: parameter {name!r} has type {param_type!r}, which is"
                f" not one of {list(node_types.PARAM_TYPES)}")
        params[str(name)] = node_types.Param(
            type=param_type,
            default=spec.get("default"),
            affects_output=bool(spec.get("affects_output", True)),
            options=tuple(str(o) for o in (spec.get("options") or ())),
            minimum=spec.get("minimum"),
            maximum=spec.get("maximum"),
            placeholders=tuple(str(p) for p in (spec.get("placeholders") or ())),
            required=bool(spec.get("required", True)),
        )
    return params


def _node_output(manifest: Manifest, kind: str, entry: dict) -> str:
    produced = _resolve_type(manifest, entry.get("output_type")) or ""
    if produced and content.owner_of(produced) != manifest.id:
        # A node makes its OWN type, with the one exception the engine states:
        # a type it keeps the rows for and no longer produces. Without this a
        # plugin could declare `output_type: "mpa/page"` and write into the
        # pages of every report in the holdings.
        #
        # And the exception is not open either: the manifest has to CLAIM the
        # kind of file that type divides. Being allowed to make pages and
        # having said you read PDFs are two different statements, and a plugin
        # that made only the first would be writing into `pages` for files it
        # never declared it could open.
        divides = content.contributed(produced)
        claimed = {e.get("subdivides") for e in manifest.file_types}
        if not divides or produced not in claimed:
            raise ManifestError(
                f"{kind}: produces {produced!r}, which is not this plugin's"
                f" type — a node makes what its own manifest declares, and a"
                f" type the engine gave up may only be made by a plugin whose"
                f" `file_type` says its files divide into it")
    return produced


def _states_facts(kind: str, entry: dict, input_type: str) -> bool:
    states_facts = bool(entry.get("attributes", False))
    if states_facts and input_type != content.FILE:
        # An attribute is a statement about a FILE, and `attributes.put`
        # replaces the whole set for (file, step). A step over the parts of a
        # file would call it once per part, and each part would erase what the
        # one before it said — a seven-page report ending up described by
        # whatever page seven happened to know.
        raise ManifestError(
            f"{kind}: states attributes but works on {input_type} — what is"
            f" known about a file is derived from the file, and a step over its"
            f" parts would have each part overwrite the others")
    return states_facts


def _node_version(kind: str, entry: dict) -> str:
    """A node's own version, or "" for one that leaves it to its plugin."""
    raw = entry.get("version")
    if raw is None:
        return ""
    version = str(raw).strip()
    if not version or "@" in version:
        raise ManifestError(
            f"{kind}: version {raw!r} is not a version — it joins the step"
            f" fingerprint as `plugin@version`, so it can be neither empty"
            f" nor contain '@'")
    return version


def _writes(entry: dict, input_type: str, produced: str) -> tuple:
    """What a plugin's step leaves behind, for the canvas and for `warnings`.

    Mostly NOT declared by the plugin, because a plugin does not write: the
    host stores what a step returns, and it can see what came back. One thing
    is: a RENDITION, because bytes a reader is served have to be visible on the
    canvas, and "the host noticed some came back" is not something a person can
    see before running the graph.

    A step that PRODUCES items has them projected into the passage index there
    and then (`executors.remote`), with no projection node between — a plugin's
    pictures are searchable before any `store.*` has looked at them. That used
    to be a `W_PASSAGE` write of its own beside `W_ITEMS`, and it said nothing
    the item write did not: making an indexable item IS putting it in the
    index, here and in `store.item` alike. One badge, and the projection
    follows the items rather than being declared beside them.
    """
    out = []
    if produced and produced != input_type:
        out.append(node_types.Write(node_types.W_ITEMS, node_types.T_DERIVED))
        if _below_the_passage(input_type, produced):
            out.append(node_types.Write(node_types.W_BLOCKS,
                                        node_types.T_DERIVED))
    if entry.get("renditions"):
        out.append(node_types.Write(node_types.W_RENDITION,
                                    node_types.T_PROJECTION))
    if entry.get("attributes"):
        out.append(node_types.Write(node_types.W_ATTRIBUTES,
                                    node_types.T_DERIVED))
    if entry.get("text"):
        out.append(node_types.Write(node_types.W_TEXT, node_types.T_DERIVED))
    return tuple(out)


def _below_the_passage(input_type: str, produced: str) -> bool:
    """Does this step make the LAYOUT of what it worked on, rather than a
    searchable part of a file?

    Derived rather than declared, and that is the point: a type that hangs off
    the step's own input and says it is not indexable IS the level below the
    passage — a layout block, a cell, a region. There is nothing else it could
    be, so a second manifest key saying `blocks: true` could only ever
    disagree with the first.

    This is what `nodes.writes_blocks` reads, and therefore how the semantic
    step and the document assembly find a block producer without knowing its
    name. Until 2026-08-25 they knew two: `("layout.native", "layout.paddle")`,
    spelled into `work.py`.
    """
    if not content.known(produced):
        return False
    declared = content.get(produced)
    return declared.parent == input_type and not declared.indexable


def _dynamic_outputs(kind: str, entry: dict, params: dict) -> str | None:
    """The parameter a node's ports are read out of, checked.

    `outputs_of` iterates that parameter's value looking for ids. Pointed at a
    parameter that does not exist, or at one that holds a number, it yields no
    ports at all — and a node with no ports is a node nothing can be connected
    to, with no error to say why."""
    declared = entry.get("dynamic_outputs") or None
    if declared is None:
        return None
    declared = str(declared)
    if declared not in params:
        raise ManifestError(
            f"{kind}: dynamic_outputs names {declared!r}, which is not one of"
            f" its parameters ({sorted(params)})")
    if params[declared].type not in ("outcomes", "rules"):
        raise ManifestError(
            f"{kind}: dynamic_outputs names {declared!r}, whose type is"
            f" {params[declared].type!r} — ports can only be read out of an"
            f" 'outcomes' or 'rules' parameter")
    return declared
