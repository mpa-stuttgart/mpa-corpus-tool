"""The plugin object: what it contributes, and how it does the work."""
from __future__ import annotations

import contextlib
import inspect
import os
import threading
import time
import urllib.request  # noqa: F401  (tests patch `plugin.urllib.request`)
from pathlib import Path
from typing import Callable, Iterable

from mpa_plugin_sdk import cpu, tokens
from mpa_plugin_sdk import step as _step_module
# The values and the step live beside this module and are named from here
# too, the address every plugin and test has used for them.
from mpa_plugin_sdk.step import (Derived, Step, _derived_clear,  # noqa: F401
                                 _derived_gates)
from mpa_plugin_sdk.values import (Answer, Capability,  # noqa: F401
                                   HostUnreachable, Made, Media, Rendition,
                                   Result)

#: How many items of ONE slice a plugin works on at a time
#: (`MPA_PLUGIN_PARALLEL`, 1 disables it).
#:
#: Four rather than one because a handler's time is spent WAITING — on the
#: host's bytes, on the host's model, on Tesseract — and a slice is sixty-four
#: items by default. It is bounded rather than unbounded because each worker
#: costs the host a connection and the model a queue slot; the model server's
#: own parallelism (`OLLAMA_NUM_PARALLEL`) is what decides whether the calls
#: overlap or merely queue, and a queue here is no worse than the serial run
#: it replaces (the chat timeout is ten minutes).
PARALLEL = max(1, int(os.environ.get("MPA_PLUGIN_PARALLEL") or 4))


def _width(stated) -> int:
    """The width a request asks for (`parallel`), else `PARALLEL`."""
    try:
        return max(1, int(stated)) if stated is not None else PARALLEL
    except (TypeError, ValueError):
        return PARALLEL

CONTRACT = "1.0"

#: The UI contract this SDK writes modules against. Goes into the manifest as
#: `presentation.ui.ui_sdk`; a host speaking a different major refuses the
#: module visibly rather than loading it and failing later and partially.
#:
#: **2** (2026-08-23): a viewer component is handed one prop, `view`, carrying
#: the file, where to go, what to paint, whether it owns the keyboard and where
#: a quote goes — per MOUNT, because the surfaces a viewer is drawn on are not
#: the same surface. `contentUrl` learned `rendition`, and a module may ship
#: files beside itself (`ui(assets=…)`). Written up in `js/plugin-sdk`.
#:
#: **2.1** (2026-08-24) added `PluginContribution.embeds`, **2.2** (2026-09-01)
#: `ViewerContext.dragQuote` — quoting a passage by dragging it. Both additive:
#: a module against 2 loads unchanged and contributes neither. **2.3**
#: (2026-09-26) `PluginFocus.passages`: the sentences a clicked claim rests
#: on; a viewer against 2.2 keeps painting `terms`. **2.4** (2026-10-24)
#: `contentUrl({rendition, make})`: a rendition made now, for a viewer, by the
#: plugin that claims the file (`Plugin.rendition`).
#: **2.5** (2026-11-06) `host.apiUrl(path)`: the host may be served under a
#: path, and an address a module writes into an `<img src>` itself is placed
#: under it there.
#: **3.0** (2026-12-21) drops `host.desktop`: there is no desktop shell any
#: more. A module that never touched it loads once its manifest says 3.
UI_SDK = "3.0"

#: What a fact about a file may BE. The host keeps the same list
#: (`mpa_corpus.fields.FIELD_TYPES`) and `test_plugin_states_facts` holds the
#: two against each other — a drift would be silent in the worst direction,
#: with the SDK letting an author declare a type the host then refuses at
#: enable time, on somebody else's deployment.
#:
#: `text` and `date` arrived on 2026-08-29, when the field became something a
#: pipeline declares and the type became the thing that says what may be asked
#: of the value.
FIELD_TYPES = ("string", "text", "int", "date", "enum", "multi")


class Plugin:
    """One plugin: its identity, what it contributes, and its handlers."""

    def __init__(self, id: str, version: str,
                 name: dict[str, str] | None = None,
                 requires: list[dict] | None = None,
                 contract: str = CONTRACT) -> None:
        if not id or not version:
            raise ValueError("a plugin needs an id and a version — the version "
                             "enters every step fingerprint the host builds")
        for bad in (":", "/", "@"):
            if bad in id:
                raise ValueError(
                    f"plugin id {id!r} may not contain {bad!r}: those separate "
                    f"a plugin from what it contributes, and the HOST does the "
                    f"separating")
        self.id = id
        self.version = version
        self.contract = contract
        self.name = dict(name or {})
        self.requires = list(requires or [])
        self._content_types: list[dict] = []
        self._nodes: list[dict] = []
        self._handlers: dict[str, Callable] = {}
        self._store = None
        self._accepts: list[dict] = []
        self._placement: Callable | None = None
        self._ui: dict = {}
        self._file_types: list[dict] = []
        self._fields: list[dict] = []
        self._media: dict[str, dict] = {}
        self._made: dict[str, dict] = {}
        self._readiness: Callable | None = None

    # -- contributions --------------------------------------------------------

    def content_type(self, id: str, parent: str | None = None,
                     name: dict[str, str] | None = None,
                     name_plural: dict[str, str] | None = None,
                     citable: bool = True, indexable: bool = True,
                     locator: dict[str, str] | None = None,
                     label: dict[str, str] | None = None,
                     visual: str = "", described: bool = True) -> None:
        """Declare a kind of addressable part.

        `id` is a BARE name — the host prefixes this plugin's namespace, and a
        plugin that could choose its own could claim a built-in one. `parent`
        is bare for one of this plugin's own types and written out in full
        (`mpa/file`) for anyone else's.

        `name_plural` is what SEVERAL of them are called, per locale. Say it
        for a type a file is divided INTO: the host prints "how big is this
        file" as a count beside this word — "40 Blätter", "12 Folien" — and
        without it the singular is used rather than a plural guessed from it,
        because pluralising somebody else's word in somebody else's language is
        not a rule the host has any business inventing.

        `label` is how a citation into one of these READS, per locale: a
        template over your own locator's fields, `{"de": "Blatt {sheet}"}`. The
        host will not invent one — it does not read locators — so without it a
        citation shows the file and no place. Declare it here rather than only
        in a browser module: the same string is what the model reads in the
        prompt, and a plugin with no browser module has no other way to say
        it.

        `visual` says that an item of this type HAS A PICTURE, and how the host
        gets it — which is what puts it in front of the platform's own vision
        steps (`vision.describe`, `llm.review`, `embed.visual`) without
        the plugin writing a single one of them. Three values a plugin may use:

          * `"drawn"` — the host asks this plugin's `@media` handler. The
            honest answer for anything the host cannot decode, and the one that
            keeps "what a picture of this looks like" with you.
          * `"file"` — the item IS a file and the file's bytes are the picture.
            No round trip, and it keeps working while you are down.
          * `"blob"` — the item's own bytes, which you handed the host as
            `Made(blob_ref=…)`.

        Leave it empty for a type there is nothing to look at. Declaring a
        picture you cannot produce makes every vision step over it fail one
        item at a time, which is a slower and less legible failure than not
        declaring one.

        `described` is the OTHER question about a picture, and only means
        anything where `visual` is set: is one of these a SUBJECT — something
        the corpus describes, judges and classifies. Almost always yes, which
        is why it defaults that way. Say `described=False` for a type that can
        be drawn without that being what it is for: a page is drawn in order to
        be transcribed, and enrolling every page of every report in
        `vision.describe` would spend a GPU on an answer nobody asked for.
        The two used to be one word here, and a type that admitted to being
        drawable was thereby enrolled."""
        allowed = ("", "drawn", "file", "blob")
        if visual not in allowed:
            raise ValueError(
                f"{self.id}: content type {id!r} declares visual={visual!r} —"
                f" one of {allowed[1:]} or nothing")
        entry = {
            "id": id, "parent": parent, "name": dict(name or {}),
            "citable": citable, "indexable": indexable,
            "locator": dict(locator or {}),
            "label": dict(label or {}),
        }
        # Emitted only when there IS one. The host digests the manifest and
        # refuses a plugin whose manifest moved under an unchanged version, so
        # a field added here with a default would change the digest of every
        # plugin already deployed — each of which would then have to bump a
        # version that is part of the step fingerprint, rekeying results that
        # did not change. A new optional field says nothing when it is unset.
        if name_plural:
            entry["name_plural"] = dict(name_plural)
        if visual:
            entry["visual"] = visual
        # Emitted only when it is the unusual answer, for the digest reason
        # above: `described` is true for every type that has ever declared a
        # picture but a page, so writing it out by default would move the
        # manifest of every plugin already deployed.
        if visual and not described:
            entry["described"] = False
        self._content_types.append(entry)

    def node(self, kind: str, input_type: str, output_type: str | None = None,
             group: str = "model", outputs: tuple[str, ...] = ("out", "error"),
             params: dict | None = None, model_param: str | None = None,
             singleton: bool = False, reads_source: bool = False,
             renditions: tuple[str, ...] | list[str] = (),
             attributes: bool = False, text: bool = False,
             requires: str = "", aspects: tuple[str, ...] | list[str] = (),
             name: dict[str, str] | None = None,
             description: dict[str, str] | None = None,
             version: str | None = None):
        """Declare a node kind and register the handler that runs it.

        `name` is what this step is CALLED on the canvas, per locale, and
        `description` is what it DOES — the tooltip, one sentence and ideally
        an example. Say both. The host's own steps are named in the editor's
        message catalogue, which a third party cannot add to, so without a name
        here your step is drawn as its raw id (`pdf:transcribe`) beside cards
        that read "Transcribe page". That is not a cosmetic difference: the
        person choosing between two steps in a palette is choosing on the
        strength of that line.

        `text=True` says this step produces a READING of a part — the text of
        a page, a sheet, a slide. Set it on a step that returns `text`, and on
        a divider whose `Made` items carry it: several branches may read the
        same part, `store.text` publishes one of them, and a producer that
        did not say so is never in the running.

        `requires` names something that has to be INSTALLED where this
        plugin runs — a binary, a mount, a model server: the bare id of one of
        the capabilities your `@readiness` handler reports. It is the other
        half of that report. Reporting alone puts a red line on a status page;
        naming it here is what makes the host's scheduler hold the step back
        (reason `not_ready`) rather than hand it three thousand files to fail
        one at a time. A capability nobody reports on is treated as present —
        a requirement nobody knows how to check is not a reason to hold work
        back.

        `aspects` names what a file has to be analysed FOR before this step
        runs at all. A real corpus is hundreds of files and nobody wants every
        one of them transcribed by a vision model; an aspect is how a deployment
        says which of them it wants. Declare the aspects your step SERVES —
        `["vlm-text"]` on a transcription, `["figures"]` on something that works
        on crops — and it is computed only for files that ask for one of them.
        Any one is enough: the sets are intersected, never required together.

        Leave it empty and your step runs for every file, which is what every
        step did before aspects existed. That is the safe default and it is
        rarely the right one for anything that spends a model.

        An annotation is a CAP: a step that names an aspect is for that and
        nothing else, even when the step below it runs unconditionally. That is
        what lets a better-but-expensive arm sit beside a cheap one and be
        switched off without the cheap one going with it.

        Do not use this for "my binary is missing" — that is `requires` above,
        and the two are deliberately different words: `requires` is about the
        MACHINE and is reported live by `@readiness`, this is about the WORK and
        travels in the manifest, because what a step is for changes only when
        its code does.

        `version` is the version of THIS step's code, and it is what the
        step's results are keyed by. Leave it out and the plugin's version
        stands in, which means every step of the plugin is computed again
        whenever the plugin's version moves — for any reason, including a new
        step beside this one. Name it, and bump it when what THIS step makes
        changes (its code, a helper it calls, a default it reads); the
        plugin's version still moves with every change to the manifest, but it
        no longer takes this step's results with it. To start naming versions
        without recomputing anything, pin each existing step to the plugin
        version it last ran under: the key is the same string.

        `attributes=True` says this step states facts about a file —
        `Result(attributes={...})`, under the bare names you declared with
        `Plugin.field`. Only on a node whose `input_type` is `mpa/file`: the
        host replaces the whole statement of a step for a file, so a step over
        the PARTS of a file would have each part erase what the last one said.

        The handler takes `(step, item)` and returns a `Result`, a list of
        `Made`, a string (shorthand for text on the default port), or None to
        leave the item pending. It may also take `(step, items)` — declare the
        second parameter as `items` and it is called once per slice, which is
        what a step batching into one model call wants."""
        def register(fn: Callable) -> Callable:
            self._nodes.append({
                "kind": kind, "group": group, "input_type": input_type,
                "output_type": output_type, "outputs": list(outputs),
                "params": dict(params or {}), "model_param": model_param,
                "singleton": singleton, "reads_source": reads_source,
                # Emitted only when there IS one, for the digest reason the
                # other optional fields carry: a field that always appeared
                # would move the manifest of every deployed plugin.
                **({"name": dict(name)} if name else {}),
                **({"description": dict(description)} if description else {}),
                # Whole-file forms this step produces. Declared rather than
                # inferred from what comes back: a step that publishes has to
                # SAY so, or the canvas cannot show where bytes a reader is
                # served come from. Emitted only when there are any — a field
                # that always appeared would move the digest of every deployed
                # manifest.
                **({"renditions": [str(r) for r in renditions]}
                   if renditions else {}),
                # That this step states facts ABOUT the file. Declared for the
                # same reason a rendition is, and one more: `work
                # .attribute_steps` decides whose word beats whose off the node
                # TYPE, before the step has ever run. A writer the graph cannot
                # see writes rows that nothing reads and nothing invalidates.
                **({"attributes": True} if attributes else {}),
                # That this step produces a READING of a part — the text of a
                # page, of a sheet, of a slide. Declared, because "which text
                # version does this node read" is answered by walking upstream
                # for a producer BEFORE anything has run, and a producer the
                # walk cannot recognise is one `store.text` will never
                # choose. Several branches may read the same part and exactly
                # one is published; saying nothing means never being in the
                # running.
                **({"text": True} if text else {}),
                # What has to be INSTALLED where this plugin runs before the
                # step can do anything — the bare id of one of the
                # capabilities your `@readiness` handler reports. The host
                # namespaces it like everything else you contribute
                # (`tesseract` -> `pdf/tesseract`) and its scheduler holds the
                # step back with the reason `not_ready` instead of handing it
                # work it will fail item by item.
                **({"requires": requires} if requires else {}),
                # Which aspects this step serves. Emitted only when there are
                # any, for the digest reason the other optional fields carry: a
                # field that always appeared would move the manifest of every
                # deployed plugin.
                **({"aspects": [str(a) for a in aspects]} if aspects else {}),
                # The version of this step's code, which keys its results.
                # Emitted only when there is one: absent, the host keys the
                # step by the plugin's version, as it always did.
                **({"version": str(version)} if version else {}),
            })
            self._handlers[kind] = fn
            return fn
        return register

    def readiness(self, fn: Callable) -> Callable:
        """Report what this plugin can do right now — called on every check.

        The handler takes nothing and returns a list of `Capability`. Called on
        each check rather than once at import, because the interesting cases
        CHANGE while the process runs: a mount goes away, a model server comes
        up, a licence expires. A cached answer would be a status page that is
        confidently wrong.

        Keep it cheap and keep it local. It is polled, it must not reach the
        host, and it must not raise — a check that throws is reported as "this
        plugin cannot say", which is a third state and an honest one.
        """
        self._readiness = fn
        return fn

    def ready(self) -> dict:
        """The report, as the host asks for it."""
        if self._readiness is None:
            return {"ready": True, "capabilities": []}
        found = self._readiness() or []
        if isinstance(found, Capability):
            found = [found]
        entries = [c.payload() for c in found]
        return {"ready": all(e["ok"] for e in entries), "capabilities": entries}

    def ui(self, module, styles=None, assets=None, ui_sdk: str = UI_SDK) -> None:
        """Contribute a browser module — a viewer, drawn inside the host's page.

        `module` (and `styles`) are FILES ON DISK here. The manifest carries the
        path the host fetches them under, and `asgi_app` serves them from the
        plugin; the host proxies both under its own origin, so the browser never
        talks to a plugin and a third party's module is exactly as
        (un)privileged as a first-party one.

        `assets` is a DIRECTORY of everything else that module needs at runtime
        — a worker, a WASM decoder, a font, a sprite. One file was enough while
        a viewer was a list; it stopped being enough the moment a viewer had to
        decode a format, because a decoder that runs off the main thread is by
        definition a second file. The host serves them next to the module
        (`/api/plugins/{id}/ui/…`), so a bundle that addresses them relative to
        `import.meta.url` resolves correctly without knowing where it is
        mounted or under which id this deployment registered the plugin.

        What a plugin may not do with them is smuggle privilege: the host
        serves an ALLOW-LIST of kinds (see `mpa_plugin_sdk.ui_assets`) and
        refuses a path that leaves the directory.

        Build with `vue`, `pinia`, `vue-i18n` and `vue-router` EXTERNAL. The
        host's page declares an import map that resolves them to its own
        instances; a bundled copy of Vue is not a size problem but a
        correctness one — see `js/plugin-sdk/README.md`."""
        module = Path(module)
        if not module.is_file():
            raise ValueError(f"{self.id}: ui module {module} does not exist —"
                             f" a manifest that promises one the host cannot"
                             f" fetch makes the plugin listed and unopenable")
        self._ui = {"module": module, "ui_sdk": ui_sdk}
        if styles is not None:
            styles = Path(styles)
            if not styles.is_file():
                raise ValueError(f"{self.id}: ui styles {styles} does not exist")
            self._ui["styles"] = styles
        if assets is not None:
            assets = Path(assets)
            if not assets.is_dir():
                raise ValueError(
                    f"{self.id}: ui assets {assets} is not a directory — the"
                    f" manifest would promise files the host cannot fetch, and"
                    f" the viewer would fail at its first decode rather than"
                    f" at start-up")
            self._ui["assets"] = assets

    def field(self, id: str, type: str = "string",            # noqa: A002
              name: dict[str, str] | None = None, facet: bool = False,
              vocabulary: str = "", icon: str = "") -> None:
        """Declare a fact your steps may state about a FILE.

        A content type says what an item IS; a field says what can be KNOWN
        about a file — `author`, `sheet_count`, `revision`. It has to be
        declared for the same reasons a content type does: something has to
        give it a name in each language and a type the inspector can render,
        and the host refuses a fact under a name nothing declared rather than
        writing a row nobody can label.

        `id` is a BARE name and the host prefixes your namespace
        (`docx/author`), so two plugins cannot claim the same fact and no
        plugin can claim one of the host's. That last part is the point: the
        engine's own fields (`doc_type`, `mpa_no`, `title_guess`) are COLUMNS
        on `files` that the search ladder filters on in SQL, and a plugin
        writing into one would be reaching into the search.

        `type` is one of string / text / int / date / enum / multi. It is what
        the value MEANS, and it decides how the fact is validated on the way in
        and what may be asked of it: `int` is the one comparable kind, `date`
        is `YYYY[-MM[-DD]]` and is refused if it is not, `text` is long and
        never a badge, `multi` is the one that holds more than one value.
        `text` and `date` arrived on 2026-08-29 with the same two kinds at the
        host end — a summary and a test date had been `string` because there
        was nothing truer to say. `facet=True` offers it in the filter
        surface. `vocabulary` names the group in the `vocabulary` table whose
        rows LABEL and illustrate this field's values, so what a value is
        called stays a deployment's to edit rather than yours to ship. `icon`
        is an SVG string for the facet header, sanitised by the host.

        Stating one is `Result(attributes={"author": "..."})` from a node
        declared `attributes=True` — see `Plugin.node`.
        """
        bare = (id or "").strip()
        if not bare or "/" in bare:
            raise ValueError(
                f"{self.id}: field {id!r} — a bare name, no '/': the host"
                f" prefixes the namespace, which is what stops two plugins"
                f" claiming the same fact")
        if type not in FIELD_TYPES:
            raise ValueError(
                f"{self.id}: field {bare!r} is of type {type!r} — one of"
                f" {', '.join(FIELD_TYPES)}, or no interface can render it")
        entry = {"id": bare, "type": type, "facet": bool(facet),
                 "name": dict(name or {})}
        # Optional and omitted when unset, like every other optional field: the
        # host refuses a manifest that moved under an unchanged version, so a
        # key that always appeared would rekey every deployed plugin.
        if vocabulary:
            entry["vocabulary"] = str(vocabulary)
        if icon:
            entry["icon"] = str(icon)
        self._fields.append(entry)

    def file_type(self, media_type: str = "", extensions=(), icon: str = "",
                  name: dict[str, str] | None = None,
                  subdivides: str = "") -> None:
        """Say what a file of this kind is called, what it looks like, and what
        it is divided into.

        `media_type` is what the file IS on the wire — `application/pdf`.
        Note that this is a different thing from `content_type()` above, which
        declares a kind of addressable PART; the parameter was called
        `content_type` here too once, and the collision was live in one
        sentence, because the host compares this value against
        `files.content_type`.

        `subdivides` is the bare id of the one type of yours a file of this
        kind is DIVIDED into — a PDF into pages, a workbook into sheets. It is
        the link nothing else could make: `file_type` said what a file is
        called, a node said what it produces, and no declaration joined them.
        With it the host can say "there are thirty files of this kind and no
        branch of this graph produces their parts" before a run, and can refuse
        two graphs that would divide the same kind of file two ways — which is
        otherwise only catchable one file at a time, at write time. A file is
        subdivided once (`mpa_corpus.items`), so naming a second type for the
        same media type is a manifest the host declines.

        The icon is an SVG STRING and the host sanitises it against an
        allowlist before it ever reaches a page — it is inlined so it can take
        the host's colour, and inlining is the reason it cannot be trusted.
        Keep it to shapes, give it a `viewBox`, and use `currentColor`."""
        if not media_type:
            raise ValueError(f"{self.id}: a file type needs a media type")
        entry = {
            "content_type": media_type,
            "extensions": [str(e) for e in extensions],
            "icon": icon,
            "name": dict(name or {}),
        }
        # Emitted only when there IS one, like `visual` on a content type and
        # for the same reason: a field that always appears would change the
        # digest of every manifest already deployed, and the digest is what
        # holds a version to its meaning.
        if subdivides:
            entry["subdivides"] = subdivides
        self._file_types.append(entry)

    @property
    def renders(self) -> tuple[str, ...]:
        """The bare content types this plugin can draw."""
        return tuple(sorted(self._media))

    @property
    def ui_files(self) -> dict:
        """`{"module": Path, "styles": Path}` — what `asgi_app` serves."""
        return {k: v for k, v in self._ui.items()
                if k in ("module", "styles") and isinstance(v, Path)}

    @property
    def ui_assets(self) -> Path | None:
        """The directory beside the module — a worker, a decoder, a font."""
        found = self._ui.get("assets")
        return found if isinstance(found, Path) else None

    def media(self, content_type: str, media_type: str = "image/png"):
        """Render an item of this type on demand — a page image, a crop.

        `content_type` is a BARE id of this plugin's own types, as everywhere
        else. The handler takes `(step, item)` and returns `Media`; `item`
        carries the locator the item was stored with and a `content_url`, so a
        renderer reaches the source bytes exactly as an analysis step does, and
        is exactly as unable to reach anything else.

        Declared in the manifest so the host knows a rendering EXISTS without
        asking — a viewer can lay out a page image slot before the first byte
        arrives, instead of discovering a 404."""
        def register(fn: Callable) -> Callable:
            self._media[content_type] = {"handler": fn, "media_type": media_type}
            return fn
        return register

    def render(self, request: dict, host: str = "", secret: str = "") -> Media:
        """Produce one rendering. Raises `LookupError` for a type this plugin
        does not render, which is the host's 404."""
        wanted = str(request.get("content_type") or "")
        # The host asks by the FULL id. Your own types you declared bare and
        # the host prefixed, so the prefix comes off again — unless you
        # declared a type in full, which is only possible for one the engine
        # gave up producing (`mpa/page`). Try what you wrote, then what you
        # wrote without the namespace.
        bare = wanted.split("/", 1)[1] if "/" in wanted else wanted
        entry = self._media.get(wanted) or self._media.get(bare)
        if entry is None:
            raise LookupError(f"{self.id}: renders no {wanted!r}")
        bare = wanted if wanted in self._media else bare
        step = Step(kind=f"media:{bare}", step_key="",
                    params=dict(request.get("params") or {}),
                    input_type=wanted, output_type=entry["media_type"],
                    host=host, secret=secret)
        try:
            made = entry["handler"](step, dict(request.get("item") or {}))
        finally:
            step._let_go()
        if not isinstance(made, Media):
            made = Media(data=bytes(made), media_type=entry["media_type"])
        elif made.media_type == "application/octet-stream":
            made.media_type = entry["media_type"]
        return made

    def rendition(self, kind: str, media_type: str, of: Iterable[str]):
        """Make a whole-file rendition when a VIEWER asks, not only in a run.

        A rendition is normally made by a step and recorded with its result
        (`node(renditions=)`, `Step.derived`). A viewer that cannot draw the
        file as it is — a Word 97–2003 file the browser does not read — would
        otherwise wait for the analysis to reach it. Declared here, the host
        asks this plugin for the form when a viewer wants it and no step has
        made it yet (`GET /api/content/{id}?rendition=…&make=1`).

        `of` are the media types of files this plugin claims (`file_type`) the
        form is made of. The handler takes `(step, item)` like a node — `item`
        is the file, with its `content_url` — and returns `Media` or bytes.
        Use `step.derived` in it: the step records nothing (a rendition is
        recorded by the step that says it makes it), but what was made stays in
        this process's memory, and the run that reaches the file later finds it
        there instead of making it again.

        Raise `HelperRefused` for a file that cannot be made into the form (the
        host answers 422), `LookupError` for "not here" (the host serves the
        file), `HostUnreachable` for a helper that is away (503)."""
        def register(fn: Callable) -> Callable:
            self._made[kind] = {"handler": fn, "media_type": media_type,
                                "of": sorted({str(m).strip().lower() for m in of})}
            return fn
        return register

    @property
    def makes(self) -> tuple[str, ...]:
        """The rendition kinds this plugin makes on request."""
        return tuple(sorted(self._made))

    def make_rendition(self, request: dict, host: str = "",
                       secret: str = "") -> Media:
        """Make one rendition on request. Raises `LookupError` for a kind this
        plugin does not make, which is the host's cue to serve the file."""
        kind = str(request.get("kind") or "")
        entry = self._made.get(kind)
        if entry is None:
            raise LookupError(f"{self.id}: makes no rendition {kind!r}")
        step = Step(kind=f"rendition:{kind}", step_key="", params={},
                    input_type="mpa/file", output_type=entry["media_type"],
                    host=host, secret=secret)
        try:
            made = entry["handler"](step, dict(request.get("item") or {}))
        finally:
            step._let_go()
        if not isinstance(made, Media):
            made = Media(data=bytes(made), media_type=entry["media_type"])
        elif made.media_type == "application/octet-stream":
            made.media_type = entry["media_type"]
        return made

    def storage(self, store, accepts: list[dict] | None = None,
                placement: Callable | None = None) -> None:
        """Hold bytes for the platform, under a policy the host can READ.

        Each `accepts` rule may name `content_types` (exact or `image/*`),
        `path_patterns`, `min_size`/`max_size` and a `priority`; every clause
        it leaves out is a clause it does not care about, so
        `[{"priority": 1}]` is "everything, at the bottom of the pile". The
        highest priority among all providers wins.

        `placement` is the exception — a callable taking
        `(content_type, size, name)` and returning a priority or None. It is
        only asked when NO declared rule fits, because a policy that has to be
        asked about cannot be reviewed in a compose file."""
        self._store = store
        self._accepts = list(accepts or [])
        self._placement = placement

    @property
    def store(self):
        return self._store

    def placement_for(self, content_type: str, size, name: str):
        if self._placement is None:
            return None
        return self._placement(content_type, size, name)

    # -- what the host asks ---------------------------------------------------

    def manifest(self) -> dict:
        return {
            "id": self.id,
            "contract": self.contract,
            "version": self.version,
            "name": dict(self.name),
            "requires": list(self.requires),
            "analysis": {
                "nodes": [dict(n) for n in self._nodes],
                **({"fields": [dict(f) for f in self._fields]}
                   if self._fields else {}),
            },
            "presentation": {
                "content_types": [dict(t) for t in self._content_types],
                **({"file_types": [dict(f) for f in self._file_types]}
                   if self._file_types else {}),
                # What this plugin can DRAW, so a viewer can lay out a slot
                # before the first byte arrives instead of discovering a 404.
                **({"media": [{"content_type": bare,
                               "media_type": entry["media_type"]}
                              for bare, entry in sorted(self._media.items())]}
                   if self._media else {}),
                # What this plugin makes of a whole file when a viewer asks.
                **({"renditions": [{"kind": kind, "media_type": entry["media_type"],
                                    "of": list(entry["of"])}
                                   for kind, entry in sorted(self._made.items())]}
                   if self._made else {}),
                # The PATHS the host fetches from, not the files on disk: the
                # manifest describes an address, and where the bytes sit is
                # this process's business.
                **({"ui": {"module": "/ui.js", "ui_sdk": self._ui["ui_sdk"],
                           **({"styles": "/ui.css"} if "styles" in self._ui
                              else {}),
                           # A flag and not a path: the host asks for a file by
                           # name under `/ui/`, and where this process keeps
                           # them is this process's business — the same reason
                           # `module` is an address rather than a disk path.
                           **({"assets": True} if "assets" in self._ui
                              else {})}}
                   if self._ui else {}),
            },
            # Only when there IS one, like every other optional field: the host
            # refuses a manifest that moved under an unchanged version, so a
            # flag that always appeared would rekey every deployed plugin.
            **({"readiness": True} if self._readiness is not None else {}),
            **({"storage": {
                "accepts": [dict(r) for r in self._accepts],
                "endpoint": "/content",
                "placement_endpoint": self._placement is not None,
            }} if self._store is not None else {}),
        }

    def handles(self, kind: str) -> bool:
        """Whether this plugin has a handler for that node kind.

        Asked BEFORE a slice is served, because `/run` answers as it works: by
        the time `run` below could raise `LookupError` the status line has gone
        out, and "no such kind" would arrive as a 200 with an error inside it.
        The one thing about a slice that can be known without doing it is
        whether there is anybody to do it."""
        return kind in self._handlers

    def run(self, request: dict, host: str = "", secret: str = "",
            report: Callable[[dict], None] | None = None,
            deliver: Callable[[dict], None] | None = None,
            gone: threading.Event | None = None) -> dict:
        """Do one slice. Never raises for one item's sake: a handler that
        throws fails THAT item through the `error` port, if the node declared
        one, and the rest of the slice still gets done.

        `report` is how the slice says it is moving while it runs — see
        `Step.progress`. Optional, because a plugin mounted in somebody else's
        framework may have nowhere to put the notes; the host then falls back
        to the one thing it can do without them, which is to give the whole
        call a budget.

        `deliver` takes an item's result line the moment the item is done,
        and the answer then holds only the lines not delivered. A slice the
        host gives up on — one file that keeps the plugin silent past the
        budget, a process killed halfway — loses only the items not yet done:
        before, thirty-one finished results went down with the one that never
        finished, and came back with it in the next slice, for ever
        (2026-12-17, `office:slides` at 232 of 3,166). Only when the host asks
        for it (`stream_results`, `server.asgi_app`): a host that does not
        read the lines would otherwise get an answer without them.

        `gone` is set when the host stops listening (`Step.gone`): an item
        not yet started then is not started."""
        kind = str(request.get("kind") or "")
        handler = self._handlers.get(kind)
        if handler is None:
            raise LookupError(f"{self.id}: no handler for kind {kind!r}")
        declared = next((n for n in self._nodes if n["kind"] == kind), {})
        step = _step_for(request, declared, host, secret, report)
        step._gone = gone
        items = list(request.get("items") or [])
        # Said before anything is done, and it is the one note that is not
        # about progress: it tells whoever is listening that this slice HAS
        # started, so a plugin that then goes quiet is quiet about work it
        # accepted rather than about a request that never arrived.
        step.progress("slice", done=0, total=len(items))

        if _wants_slice(handler):
            # A slice handler is on its own for the notes in between: it was
            # given the whole batch precisely because what it does to it is not
            # one item at a time, so there is no completion here to count.
            with cpu.metered() as spent:
                produced = handler(step, items) or {}
            return {"results": _slice_results(produced, spent)}

        # The items of one slice, several at a time — see PARALLEL. What a
        # handler does is wait: for the host's bytes, for the host's model, for
        # Tesseract. Sixty-four of those waits in a row is a slice that takes an
        # hour while one A100 idles between calls (2026-09-01).
        #
        # Safe by the contract rather than by luck: a handler holds no database
        # connection (it cannot — a plugin speaks HTTP to the host and nothing
        # else), and it is given ONE item, so two of them share nothing. The
        # answer stays in INPUT order; a delivered line goes out when its item
        # finishes, and the host files it by its `item_id`.
        #
        # How many at a time is the HOST's word when it says one (`parallel`):
        # it sends the whole slice in one request and knows how wide the engine
        # behind the step is (`step_parallelism`). Otherwise `PARALLEL`.
        workers = min(_width(request.get("parallel")), len(items))
        order = _file_by_file(step, items)
        work = [items[n] for n in order]
        settled = _Settled(step, len(items), declared, deliver)
        try:
            with _Computing(step) as computing:
                settled.computing = computing
                if workers > 1:
                    done = _attempt_abreast(handler, step, work, workers,
                                            settled, name=f"{self.id}-slice")
                else:
                    done = _attempt_in_turn(handler, step, work, settled)
        finally:
            step._let_go()
        attempts: list = [None] * len(items)
        for n, attempt in zip(order, done):
            attempts[n] = attempt
        return {"results": _results_of(items, attempts, declared,
                                       delivered=settled.delivered)}


def _step_for(request: dict, declared: dict, host: str, secret: str,
              report: Callable[[dict], None] | None) -> "Step":
    """The `Step` one slice's handler is given."""
    params = dict(request.get("params") or {})
    # Which parameter is the MODEL one is this node's own declaration, so
    # it is resolved here rather than in every handler that wants it.
    model_param = declared.get("model_param") or ""
    return Step(kind=str(request.get("kind") or ""),
                step_key=str(request.get("step_key") or ""),
                params=params,
                input_type=str(request.get("input_type") or ""),
                output_type=str(request.get("output_type") or ""),
                host=host, secret=secret,
                model=str(params.get(model_param) or "") if model_param
                else "",
                renditions=tuple(declared.get("renditions") or ()),
                _report=report)


def _file_by_file(step: "Step", items: list) -> list[int]:
    """The order a slice's items are worked in: file by file, so a file's
    bytes are fetched once and let go as soon as its last item is done
    (`Step._settled`); the results still go back in input order."""
    owed: dict[str, int] = {}
    first: dict[str, int] = {}
    for n, item in enumerate(items):
        url = item.get("content_url")
        if url:
            owed[url] = owed.get(url, 0) + 1
            first.setdefault(url, n)
    step._owed = owed
    return sorted(range(len(items)), key=lambda n: first.get(
        items[n].get("content_url") or "", n))


#: How much CPU an item's thread must have spent since the last look for the
#: item to count as computing, in seconds. A thread blocked on a socket or a
#: lock spends next to none; one computing under a contended GIL still spends
#: a share of the interval far above this.
COMPUTING_MIN_CPU_S = 0.1


class _Computing:
    """Says, every `PROGRESS_S`, which items of the slice are computing.

    An item settled is a note (`_Settled`), and a wait at one of the host's
    doors is a note (`Step._waiting`). What was left mute is an item whose
    own work is long and opaque: python-pptx opening a 1.6 GB deck, openpyxl
    walking a workbook. No line of the plugin's code runs in between to say
    anything, so after the silence budget the host gave the slice up — at
    0/32 after 716 s, when every thread happened to be inside its own parse
    (2026-12-17) — and the same file came back in the next slice to do it
    again.

    The sign of life is the item's own thread's CPU clock, read from here
    (`time.pthread_getcpuclockid`): a thread that has computed since the last
    look is working, and the note says which items and how much. That is not
    a heartbeat for the process — a thread blocked where the SDK cannot see
    (a deadlock, a socket outside the host's doors) spends no CPU, says
    nothing, and is given up on as before. Where the platform has no such
    clock nothing is said, as before."""

    def __init__(self, step: "Step", every: float | None = None):
        self.step = step
        self.every = every or _step_module.PROGRESS_S
        self.lock = threading.Lock()
        #: item id -> (the thread's CPU clock, its reading at the last look)
        self.clocks: dict[int, tuple[int, float]] = {}
        self.over = threading.Event()
        self.watcher: threading.Thread | None = None

    def __enter__(self) -> "_Computing":
        if self.step._report is not None and hasattr(
                time, "pthread_getcpuclockid"):
            self.watcher = threading.Thread(target=self._watch, daemon=True,
                                            name="mpa-computing")
            self.watcher.start()
        return self

    def __exit__(self, *exc) -> None:
        self.over.set()

    @contextlib.contextmanager
    def item(self, item: dict):
        """The item `item` is worked on on this thread for the block."""
        if self.watcher is None:
            yield
            return
        clock = time.pthread_getcpuclockid(threading.get_ident())
        key = int(item.get("id") or 0)
        with self.lock:
            self.clocks[key] = (clock, time.clock_gettime(clock))
        try:
            yield
        finally:
            with self.lock:
                self.clocks.pop(key, None)

    def _watch(self) -> None:
        while not self.over.wait(self.every):
            self.look()

    def look(self) -> None:
        """One look: a note naming the items whose threads computed."""
        busy, spent = [], 0.0
        with self.lock:
            for key, (clock, last) in list(self.clocks.items()):
                try:
                    now = time.clock_gettime(clock)
                except OSError:
                    continue
                self.clocks[key] = (clock, now)
                if now - last >= COMPUTING_MIN_CPU_S:
                    busy.append(key)
                    spent += now - last
        if busy:
            self.step.progress("computing", items=sorted(busy),
                               cpu_s=round(spent, 1))


class _Settled:
    """One counter for both paths of `Plugin.run`, so the host reads the same
    line whether a slice ran four abreast or one at a time. Under a lock
    because the parallel path settles items on four threads; the number it
    carries is "how many of this slice are done", not a position.

    With `deliver` an item's result line leaves here as soon as the item is
    done (`Plugin.run`), in the order items finish: the host files a line by
    its `item_id`. A failure the node has no `error` port for is not
    delivered — it fails the slice at the end, as it always did."""

    def __init__(self, step: "Step", total: int, declared: dict | None = None,
                 deliver: Callable[[dict], None] | None = None):
        self.step, self.total = step, total
        self.declared, self.deliver = declared or {}, deliver
        self.count = 0
        self.delivered: set[int] = set()
        self.lock = threading.Lock()
        #: Says which items are computing while they are (`_Computing`).
        self.computing: _Computing | None = None

    def one_more(self, item: dict, attempt: tuple | None = None) -> None:
        self.step._settled(item)
        if self.deliver is not None and attempt is not None:
            line = _deliverable(item, attempt, self.declared)
            if line is not None:
                self.deliver(line)
                with self.lock:
                    self.delivered.add(int(item["id"]))
        with self.lock:
            self.count += 1
            done = self.count
        self.step.progress("item", done=done, total=self.total,
                           item=item.get("id"))


def _attempt_abreast(handler, step: "Step", work: list, workers: int,
                     settled: _Settled, name: str) -> list:
    """(outcome, error) per item of `work`, `workers` at a time."""
    from concurrent.futures import ThreadPoolExecutor

    # Once the host is away it is away for the rest of the slice: the
    # items not yet started are skipped rather than each run into its
    # own timeout against a service that is restarting. What is already
    # in flight finishes — a thread cannot be taken back — so this is
    # "no new attempts", not "none".
    host_gone = threading.Event()

    def _attempt(item: dict):
        """(outcome, error, spent) for one item. `HostUnreachable` is
        raised on this worker and re-raised at the iteration below, which
        takes the whole slice back — the sequential path's rule."""
        if host_gone.is_set() or step.gone:
            return None, None, None      # never attempted; slice goes back
        attempt = None
        try:
            attempt = _attempt_one(handler, step, item, settled.computing)
            return attempt
        except HostUnreachable:
            host_gone.set()
            raise
        finally:
            # An item that FAILED is progress too: the slice moved, and
            # a step that fails every page quickly is exactly the case
            # a silence budget must not mistake for a hung one.
            settled.one_more(item, attempt)

    with ThreadPoolExecutor(max_workers=workers,
                            thread_name_prefix=name) as pool:
        return list(pool.map(_attempt, work))


def _attempt_in_turn(handler, step: "Step", work: list,
                     settled: _Settled) -> list:
    """(outcome, error, spent) per item of `work`, one after the other.

    `HostUnreachable` is not this item's failure and not the next item's
    either: the host is away, so the whole slice goes back unrun rather than
    settling every item in it as errored (`_attempt_one` lets it through)."""
    done = []
    for item in work:
        if step.gone:
            done.append((None, None, None))     # never attempted
            continue
        done.append(_attempt_one(handler, step, item, settled.computing))
        settled.one_more(item, done[-1])
    return done


def _attempt_one(handler, step: "Step", item: dict,
                 computing: _Computing | None = None) -> tuple:
    """(outcome, error, spent) of one item, measured where it runs
    (`cpu.metered`): this thread's CPU and whatever processes and helpers
    charged to it. `HostUnreachable` is raised, every other failure is the
    item's."""
    watched = (computing.item(item) if computing is not None
               else contextlib.nullcontext())
    with watched, cpu.metered() as spent:
        try:
            outcome, error = handler(step, item), None
        except HostUnreachable:
            raise
        except Exception as exc:      # noqa: BLE001
            outcome, error = None, exc
    return outcome, error, spent


def _results_of(items: list, attempts: list, declared: dict,
                delivered: set[int] = frozenset()) -> list:
    """The payloads of a slice's results not `delivered` already, in input
    order. A failure goes out through the node's `error` port, or is raised
    when it has none."""
    results = []
    for item, attempt in zip(items, attempts):
        if int(item["id"]) in delivered:
            continue
        line = _line_of(item, attempt, declared)
        if line is not None:
            results.append(line)
    return results


def _line_of(item: dict, attempt: tuple, declared: dict) -> dict | None:
    """One item's result line; None when it was not done (the host leaves it
    pending). A failure goes out through the node's `error` port, or is
    raised when it has none."""
    outcome, exc, spent = attempt
    if exc is not None:
        if "error" not in (declared.get("outputs") or ()):
            raise exc
        return _measured(Result(outcome="error", error=_said(exc))
                         .payload(int(item["id"])), spent)
    if outcome is None:
        return None
    return _measured(_coerce(outcome).payload(int(item["id"])), spent)


#: The exceptions a plugin raises to say why, in a sentence it wrote for the
#: person reading the item's failure. `KeyError` is a `LookupError` whose text
#: is only the key, so it is not among them.
_SENTENCES = (ValueError, LookupError, RuntimeError)


def _said(exc: BaseException) -> str:
    """An exception out of a handler as the item's error. A plugin's own
    sentence stays the sentence (`_SENTENCES`); anything else — an `OSError`
    out of the network or the disk, a `TypeError` out of a bug — is not a
    sentence anybody wrote for this item and says its type. A socket timeout
    was stored as the two words "timed out", which named neither what nor
    where, while the `/run` door's 500 said `TimeoutError`."""
    message = str(exc)
    if message and isinstance(exc, _SENTENCES) and not isinstance(exc, KeyError):
        return message
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


def _deliverable(item: dict, attempt: tuple, declared: dict) -> dict | None:
    """The line to deliver for an item the moment it is done, or None: not
    done, or a failure without an `error` port, which `_results_of` raises at
    the end. A result that does not coerce is that one's to raise there."""
    try:
        return _line_of(item, attempt, declared)
    except Exception:      # noqa: BLE001 -- raised again by `_results_of`
        return None


def _measured(payload: dict, spent) -> dict:
    """A result line with what its item cost (`cpu_ms`, `ms`, and `tokens`
    when a model was spent for it). Optional on the line: a host that does
    not read them ignores them, and a plugin that does not send them leaves
    the host's columns empty."""
    if spent is not None:
        payload["cpu_ms"] = spent.cpu_ms
        payload["ms"] = spent.ms
        if spent.tokens:
            payload["tokens"] = spent.tokens
    return payload


def _slice_results(produced: dict, spent) -> list:
    """The result lines of a slice handler. It was given the whole batch, so
    what the batch cost is known only as a whole: its CPU and its tokens are
    split evenly over the items it answered, and no wall clock per item is
    claimed."""
    share = (spent.cpu_ms // len(produced)) if produced else 0
    spent_tokens = tokens.shares(spent.tokens or [], len(produced))
    lines = []
    for n, (i, r) in enumerate(produced.items()):
        line = {**(r if isinstance(r, Result) else _coerce(r)).payload(int(i)),
                "cpu_ms": share}
        if spent_tokens[n]:
            line["tokens"] = spent_tokens[n]
        lines.append(line)
    return lines


def _coerce(value) -> Result:
    if isinstance(value, Result):
        return value
    if isinstance(value, str):
        return Result(text=value)
    if isinstance(value, Answer):
        # The obvious mapping, so a step whose whole job is one model call is
        # one line. An answer that did not arrive is an `error` and its reason
        # is in the detail; an answer that arrived is the text. A handler that
        # wants to treat an EMPTY answer differently from a full one — usually
        # worth one retry — builds its own Result, which is why this does not
        # try to be clever about it.
        return (Result(text=value.text) if value.ok
                else Result(outcome="error", error=value.error))
    if isinstance(value, Made):
        return Result(items=[value])
    if isinstance(value, list):
        return Result(items=list(value))
    raise TypeError(f"a handler returned {type(value).__name__}; expected a "
                    f"Result, an Answer, a Made, a list of Made, a string, "
                    f"or None")


def _wants_slice(fn: Callable) -> bool:
    """A handler whose second parameter is called `items` gets the whole slice.

    By name rather than by a flag, because the name is what the author reads
    at the call site — a handler taking `item` that quietly received a list
    would fail somewhere far from the declaration."""
    try:
        params = list(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        return False
    return len(params) >= 2 and params[1] == "items"
