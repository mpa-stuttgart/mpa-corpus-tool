"""What kinds of thing the corpus holds — the content-type registry.

A pipeline step does not work on "a page". It works on an item OF A TYPE, and
the type is what says whether that item can be cited, whether its text enters
the index, and what an address into it looks like. Until now those three facts
were spread across a `unit` string, a hard-coded table lookup and the viewer's
assumption that an address is a page number. Here they are one declaration.

Types are NAMESPACED (`mpa/page`, later `pdf/page`, `xlsx/sheet`) because the
namespace is what keeps a plugin's types from colliding with ours and with each
other's. The three built-ins carry the `mpa/` prefix although nothing else
exists yet — a prefix added later would have to be added to stored rows.

    parent      which type an item of this type hangs off. `mpa/page`'s parent
                is `mpa/file`, so a page belongs to a file and the derivation
                can cross the boundary in either direction.
    citable     may a passage be cited at this granularity. A layout block is
                real and addressable and is NOT something a report cites.
    indexable   does its text enter the search index.
    locator     the shape of the address the viewer needs to navigate to it: a
                page number for a page, a rectangle for a figure. The HOST owns
                citation identity — `(file_id, file_version, item_id, locator)` —
                and never parses a locator; it hands it to the viewer that
                declared it.

    label       how ONE item of this kind reads to a person, per locale — a
                template over the locator's own fields. The host never parses a
                locator; rendering it is the owner's job, and a template is
                what makes that possible for a plugin that ships no browser
                code at all.

`target_kind` is the odd one out and deliberately so: it is the value written
into `step_results.target_kind`, and for the three built-ins it is the word
that was already in those rows before types existed. It is STORED DATA. A type
that is new carries its id there instead, which is what every plugin type will
do — but the three that have history keep their history, because changing them
would orphan every result row the corpus already holds.

How a locator is RENDERED to a human arrived in stage 7, as `label` — after
there was something that consumed it, which is why it is a template over the
locator's fields and not the guess a rule frozen in earlier would have been.

`visual` arrived the same way, in stage 9, and for the same reason. The
question it answers is "can a vision step work on one of these?", and it used
to be answered by a JOIN: the describe step selected from `figures JOIN pages
JOIN files`, so "this item has a picture" and "this item is a crop out of a PDF
page" were the same sentence. A photograph uploaded on its own has a picture
and no page, and under that JOIN it was not refused and not queued — it was
never selected, which is the failure that leaves no trace. So the fact is
DECLARED here, beside the other three, and the vision nodes read the
declaration instead of a table name. What a type declares is HOW the host gets
the bytes, never the bytes: a type says "the bytes are the item's own", or "the
item IS a file", or "ask me" — and the analysis in between is written against
none of the three.

Where the rows go is declared the same way and for the same reason. Until
2026-08-24 `mpa/figure` named three tables of its own (`DerivedStorage`), so
"this is a crop out of a PDF" and "this row is in `figure_vectors`" were again
one sentence — and every reader of a vector channel carried a `legacy` branch
to say which. They are gone: what is said about a picture goes to
`item_statements` / `item_vectors` / `item_visual_vectors`, keyed by (type,
id), whoever made it.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from mpa_corpus import tree

#: The namespace the ENGINE'S own types live in, and the one word no plugin
#: may be called.
#:
#: Every contributed type is `{plugin_id}/{name}`, so "who owns this type" is
#: answerable from the id alone — by the host, and by a browser that has never
#: heard of the type. That only holds while one id is out of reach: a plugin
#: registered as `mpa` would contribute `mpa/page` and mean something else by
#: it. `plugins.parse` refuses the name for that reason, and the browser reads
#: the same rule (`js/app/src/lib/citations.ts`) rather than keeping a list of
#: the types the engine happens to ship today.
ENGINE = "mpa"

#: The two the engine ships. `mpa/file` is the whole file — the type a
#: document-level step works on and the root every other item hangs from.
#:
#: `mpa/page` is not the engine's by right, only by history: it is a shape of a
#: PDF (a page number) and belongs to whoever reads PDFs. It stays under this
#: prefix because its ids are in citations handed out years ago, and a name a
#: citation carries cannot be changed — see `docs/plugins/contract.md`.
#: The rows are made by `pdf:extract` and the type
#: says so
#: (`ContentType.contributed`).
#:
#: There were THREE. `mpa/figure` was here on the same argument and it did not
#: hold: a crop's id is in no citation, no URL anybody kept and no export. So
#: it was renamed rather than preserved when the detection became the PDF
#: plugin's — `pdf/figure`, 2026-08-24 — and the engine now
#: declares no picture at all.
FILE = f"{ENGINE}/file"
PAGE = f"{ENGINE}/page"

#: A declared parent that is not a type: "one of these hangs under whatever a
#: file happens to be divided into".
#:
#: `parent` names a type because in every case so far the producer knew which
#: one — a crop sits on a page, and the plugin that cuts crops is the plugin
#: that makes pages. `mpa/evidence` is the first that does not: the engine
#: assembles evidence units out of layout blocks, and which part those blocks
#: hang off is whatever the branch below it produced — a page today, a sheet or
#: a slide when a plugin brings one.
#:
#: Naming `mpa/page` here would have worked and would have been a lie of the
#: exact kind this stage removes: the engine's own analysis level declaring
#: itself to be under a PDF's pages. The three structural questions a parent
#: answers are all answerable without resolving it — a type under a part is not
#: a subdivision, is an item, and is below the passage level.
#:
#: Deliberately spelled like the node facet it corresponds to (`nodes.ANY_PART`)
#: and deliberately not imported from there: `nodes` reads this module.
UNDER_PART = "*part"

#: The engine's own analysis level: a group of layout blocks that carry ONE
#: statement, which may run across a part boundary (`docgraph.assemble`).
#:
#: Not indexable and not citable, and both for the same reason. An evidence
#: unit is a RETRIEVAL aid, not a place: its text is a slice of the text its
#: part already publishes, so indexing it would offer the same sentence twice,
#: and citing it would point a person at an address the engine cannot name —
#: where a unit sits is where its part sits, and how THAT reads belongs to
#: whoever owns the part.
#:
#: Until 2026-08-25 it was `evidence_units`, a table beside the type system
#: with its own vector table, its own name in the matrix loader and its own arm
#: in the fusion. Nothing about it needed to be its own: it is an item under a
#: part, and a hit on one is reported at that part — which `items.parent_id`
#: says, and which a `page_from` column used to say by number.
EVIDENCE = f"{ENGINE}/evidence"

#: The engine's second analysis level, and the one a textbook RAG retrieves
#: by: a PASSAGE — a run of a few hundred words cut out of a part's reading by
#: `text.chunk`, verbatim, overlapping into its neighbours (2026-09-28).
#:
#: Under a part like an evidence unit (`UNDER_PART`) and, unlike one,
#: INDEXABLE: its text is published, because the vector is the whole point of
#: a passage and the projection is the step that makes vectors — `store.item`
#: takes it (`is_indexed_item`) and embeds it together with the context line
#: its maker wrote as `label`. Not a passage LEVEL all the same
#: (`is_passage`): the part above it already publishes every word, so the
#: keyword ladder never looks in a passage, its row stays out of `items_fts`
#: (`projection.indexed`), and a dense hit on one is reported at the part that
#: holds it — the same walk an evidence hit takes. Not citable for the reason
#: an evidence unit is not: where a passage sits is where its part sits, and
#: how THAT reads belongs to whoever owns the part. What a reader highlights
#: is the passage's own sentences.
PASSAGE = f"{ENGINE}/passage"

#: A DEEP READING of a part: what a vision model says a page shows that the
#: page's own text cannot — the curves of a diagram, the cells of a table
#: nobody could lift out of the text layer, the findings on a photograph
#: (`vision.analyze`, 2026-09-28).
#:
#: An item BESIDE the part's text and never a reading OF the part. The
#: authoritative text of a page is its text layer or its OCR (decision of
#: 2026-07-22, "Whole-page VLM superseded"): a model that re-transcribes a page
#: mis-reads numbers, and `1.4301` against `1.4310` is the difference between
#: two steels. So the analysis hangs UNDER the part, like a crop and like an
#: evidence unit, and is published as a type of its own — indexed, so a word
#: that only the diagram says is found by keyword and by vector, and reported
#: at the part it sits under, so a hit reads and opens as the page. Unlike a
#: passage its row IS in `items_fts`: what it says, the part does not.
#:
#: `citable=False` for the same reason an evidence unit is: a citation the MPA
#: is handed names a report and a page, and the walk up `items.parent_id`
#: (`backend.data.embeddings._at_passage`) is what turns a hit on one of these
#: into that address. No locator, because where it sits is where its part
#: sits.
ANALYSIS = f"{ENGINE}/analysis"


def locate(conn, type_id: str, item_id: int) -> dict | None:
    """One item, addressed: its file, that file's generation, its locator.

    The three facts a host path needs about an item it did not make — which
    file it belongs to, which bytes those were, and where in them it sits — read
    through the type's own declared storage rather than out of `items`. A
    caller that spelled `FROM items` worked for everything a plugin
    contributes and returned nothing for a page of a report, which is most of
    this corpus.

    `file_version` is the ITEM's generation and not the file's current one, so
    an item made from bytes that have since been replaced can be told apart —
    which is what lets two generations of a file stand side by side while the
    newer one is derived.
    """
    store = storage(type_id)
    if store.table == "files" or not store.file_column:
        return None
    where = f" AND {store.where.format(alias='u')}" if store.where else ""
    row = conn.execute(
        f"SELECT u.{store.file_column} AS file_id, u.locator AS locator,"
        f" u.file_version AS file_version FROM {store.table} u"
        f" WHERE u.{store.id_column} = ?{where}",
        [item_id, *store.params]).fetchone()
    if row is None:
        return None
    locator = row["locator"]
    if isinstance(locator, str) and locator:
        import json as _json
        locator = _json.loads(locator)
    return {"id": int(item_id), "type": type_id,
            "file_id": int(row["file_id"]),
            "file_version": int(row["file_version"] or 1),
            "locator": locator if isinstance(locator, dict) else {}}


def contributed(type_id: str) -> str:
    """The kind of file this type divides, for one the engine keeps the rows of
    and no longer produces. Empty — falsy — for every other type."""
    return get(type_id).contributed if known(type_id) else ""


def owner_of(type_id: str) -> str:
    """The plugin id that contributed a type, empty for one the engine ships.

    The whole of "is this ours or theirs", in one place and with no list to
    keep: a type is the engine's when it sits in the engine's namespace, and
    that namespace is closed to plugins."""
    prefix = (type_id or "").split("/", 1)[0]
    return "" if prefix in ("", ENGINE) else prefix


@dataclass(frozen=True)
class ItemStorage:
    """Where items of a type are enumerated from.

    The generic `items` table is the answer for everything, and since
    2026-08-24 it is the answer for every type but one: `mpa/file` names
    `files`, because a file IS its row and there is nothing to enumerate it
    from. `mpa/figure` named `figures` and `mpa/page` named `pages`; both are
    gone, and with them the last way a retrieval path could recognise a kind of
    item by the table it sits in.

    So a type declares its table instead of being hard-coded into the
    derivation, and the derivation does not know which of them are old.
    """
    table: str
    id_column: str = "id"
    #: Extra WHERE narrowing the table to items of THIS type — empty for a
    #: table that holds exactly one. `{alias}` is the row alias.
    where: str = ""
    #: Bound parameters of `where`, in order.
    params: tuple = ()
    #: The column naming the step that MADE these items, empty where asking is
    #: meaningless. A crop exists because a detection produced it, and a step
    #: downstream of a DIFFERENT detection must not see it — a rule that used
    #: to be spelled `AND u.step_key = ?` at the two places in the derivation
    #: that knew the word `figures`.
    #:
    #: Empty for a type that hangs directly off the FILE, and that is guarantee
    #: 4 restated: a file is divided once and a second divider adopts the parts
    #: rather than making its own (`mpa_corpus.items`). So there is one set per
    #: file however many graphs want it, the producer recorded on the rows is
    #: whoever got there first, and a reader that filtered by its own divider
    #: would find the corpus empty. Only items under a PARENT are per-producer:
    #: `items.make` replaces within a step, so two detections over one page are
    #: two opinions and both stand.
    step_column: str = ""
    #: The column pointing at the FILE this item belongs to — `items.file_id`.
    #: Empty for `mpa/file` itself, which is the file.
    #:
    #: The last thing in this dataclass that was still spelled out in code
    #: rather than declared. `work._bridge_clause` — how a file's step waits for
    #: its parts and a part's step waits for its file — wrote
    #: `FROM pages bp WHERE bp.doc_id = u.id` in both directions, so the
    #: crossing worked for exactly one type and silently delivered nothing for
    #: every other. An item of a type that hangs off another item reaches its
    #: file through the same column; `parent_id` says what it hangs off.
    file_column: str = ""


#: How the host obtains a PICTURE of one item — the `visual` facet.
#:
#: An empty value is the default and means "there is nothing to look at": a
#: page of prose, a whole file, a layout block. Everything else names a WAY,
#: never a table, because the four ways differ in who holds the bytes and that
#: is exactly what the analysis must not know.
VISUAL_NONE = ""
#: The item's own bytes, in `items.blob_ref`. What a step writes when it
#: produced a picture and handed it to the host to keep.
VISUAL_BLOB = "blob"
#: The item IS a file and the file's bytes are the picture. A photograph
#: uploaded on its own: nothing was derived, nothing is stored twice, and the
#: picture is whatever the corpus already holds under `files.storage_ref`.
VISUAL_FILE = "file"
#: The owning plugin draws it on demand (`POST /media`). The honest answer for
#: a format the host cannot decode — a 400 MB TIFF, a RAW, a DICOM slice — and
#: the one that keeps "what a picture of this looks like" with the type that
#: declared it. Costs a round trip per item and fails while the plugin is down,
#: which is why it is a choice and not the rule.
VISUAL_DRAWN = "drawn"

#: There were FOUR. The fourth was `crop` — "a rectangle on a page of a PDF,
#: stored as a blob beside the report and re-cuttable from the source at the
#: same DPI when the blob is gone". It was the built-in figure's arrangement,
#: the only one of the four that predated the facet, and the only one a plugin
#: was never allowed to name. It went with that type (2026-08-24): if the
#: rectangle and the DPI can always make the picture again, the stored copy was
#: never the truth, and `drawn` says the same thing without the blob.
VISUAL_WAYS = (VISUAL_BLOB, VISUAL_FILE, VISUAL_DRAWN)


@dataclass(frozen=True)
class DerivedStorage:
    """Where the rows a step writes ABOUT an item live.

    Three tables, because there are three things a step can leave about an
    item: what it says (a statement), what that means as a vector, and what the
    item looks like as a vector. The defaults are the general ones and carry
    the item's TYPE beside its id, which is what lets one table hold the crops
    of a PDF, the photographs of a plugin and whatever comes fourth without
    their ids colliding.

    `statements` holds READINGS as well, and until 2026-08-24 it did not.
    There was a second table for those — `part_text`, one row per (part, step),
    keyed identically — on the theory that a page's transcription and a crop's
    description are different kinds of fact. They are not: both are one step's
    answer to "what does this item say", both are candidates, and exactly one
    of them is published. The split cost two pick helpers, two projection
    nodes, two embedding nodes and a facet apiece; a reading is now a statement
    with `role='read'` (`mpa_corpus.statements`).

    Nothing overrides them any more. `mpa/figure` did, into
    `figure_descriptions` / `figure_vectors` / `figure_visual_vectors`, and
    that override was the last thing in the registry asserting that one kind of
    picture is special. It bought a bare `figure_id` key and cost a `typed`
    flag threaded through nine query builders, a second dense arm, a second
    keyword arm and a `legacy` branch in every reader that walked the channels
    — all so that the crops of a PDF could be told from the photographs of a
    plugin by which TABLE they were in, which is exactly what the composite key
    is for.
    """
    #: (table, id column) of the statements — a description, a structure read,
    #: a review verdict.
    statements: tuple[str, str] = ("item_statements", "item_id")
    #: (table, id column) of the text embedding.
    vectors: tuple[str, str] = ("item_vectors", "item_id")
    #: (table, id column) of the visual embedding.
    visual_vectors: tuple[str, str] = ("item_visual_vectors", "item_id")


#: What a type gets when it says nothing: the general tables.
GENERIC_DERIVED = DerivedStorage()

#: What a type declares when it has no table of its own.
def _in_items(type_id: str, subdivision: bool = False) -> ItemStorage:
    return ItemStorage(table="items", id_column="id",
                       where="{alias}.type = ?", params=(type_id,),
                       step_column="" if subdivision else "step_key",
                       file_column="file_id")


@dataclass(frozen=True)
class ContentType:
    id: str
    parent: str | None = None
    name: dict[str, str] = field(default_factory=dict)
    #: What SEVERAL of them are called, per locale. Not decoration: half a
    #: dozen surfaces print "how big is this file" as a count beside a word,
    #: and until 2026-08-25 that word was "Seiten" everywhere, so a spreadsheet
    #: with forty indexed sheets read as forty pages. Which word it is belongs
    #: to the type that owns the parts. Empty falls back to `name` — a plugin
    #: that gives only the singular is answered with it rather than with a
    #: guessed plural, because guessing one is a per-language rule the host has
    #: no business inventing for somebody else's word.
    name_plural: dict[str, str] = field(default_factory=dict)
    citable: bool = True
    indexable: bool = True
    #: Its text RESTATES what its part already publishes — a passage is a
    #: verbatim slice of the page's words (2026-09-28). Such a type is stored
    #: and embedded but kept out of the keyword index: every word of it is
    #: found under the part already, and a second row would offer the same
    #: sentence twice. A type below the passage level that SAYS something the
    #: part does not (a deep reading, `mpa/analysis`) leaves this False and
    #: is indexed like any other indexable type.
    restates: bool = False
    #: Field name -> type, the address into an item of this kind. Empty means
    #: the item IS the whole thing it belongs to and needs no address.
    locator: dict[str, str] = field(default_factory=dict)
    #: How ONE item of this type reads to a person, per locale: a template over
    #: the item's OWN locator fields — "Blatt {sheet}", "Folie {slide}". This is
    #: the answer to the question the module header left open in stage 2, and it
    #: is a template rather than code because both the browser and the model's
    #: prompt need it, and a plugin that contributes no browser module at all
    #: still has citations that have to read like something.
    #:
    #: Empty for the three built-ins on purpose: the host owns them, so the host
    #: renders them — in its own catalogue for the interface and in its own
    #: German for the prompt, both of which are established text that a person's
    #: eye and a benchmark depend on.
    label: dict[str, str] = field(default_factory=dict)
    #: What `step_results.target_kind` holds for these items. Stored data —
    #: defaults to the id, and only the three built-ins deviate.
    target_kind: str = ""
    #: Where its items are enumerated from. Defaults to the generic `items`
    #: table, which is what a plugin type gets without saying anything.
    storage: ItemStorage | None = None
    #: Does the corpus SAY things about one of these — describe it, judge it,
    #: sort it, embed what was said.
    #:
    #: A second question about a picture, and it took until 2026-08-24 to see
    #: that it was one. `visual` said the host can obtain a picture, and every
    #: vision step read exactly that, so the two meanings were welded: a type
    #: that admitted to being drawable was thereby enrolled in `vision.describe`
    #: and `llm.review`. That is right for a figure and for a photograph, and
    #: wrong for a page — a page can be drawn, and drawing it is how it gets
    #: TRANSCRIBED, not how it gets described. Under one facet, giving a page a
    #: picture would have queued thirteen thousand of them for a description
    #: nobody wants.
    #:
    #: So `visual` answers "can I get a picture of this" (`ANY_VISUAL`,
    #: `embed.visual`) and this one answers "is one of these a subject"
    #: (`ANY_DESCRIBED`, the describing and judging family). Only meaningful
    #: where `visual` is set.
    described: bool = True
    #: How the host gets a picture of one of these — one of `VISUAL_WAYS`, or
    #: empty for a type there is nothing to look at. This is what makes a
    #: vision step's scope a DECLARATION rather than a JOIN: `vision.describe`
    #: works on any type that answers this, and on no type that does not.
    visual: str = VISUAL_NONE
    #: Where the rows a vision step writes about one of these live. Nothing
    #: deviates any more; the field stays because a host that overrides a
    #: built-in is how a deployment adapts one.
    derived: DerivedStorage | None = None
    #: The kind of FILE this type is the subdivision of, for a type the engine
    #: keeps the rows of and no longer produces. Empty for every other.
    #:
    #: True for exactly one type, `mpa/page`, and it is a statement about
    #: history rather than about design. A page is a shape of a PDF — a page
    #: number, one of a fixed count — and belongs to whoever reads PDFs. The
    #: producer moved first (2026-08-24): the engine no longer divides
    #: anything. The ROWS followed the same day — they are in `items` like
    #: everyone else's — so what is left of the exception is the NAME, which
    #: still sits in the engine's namespace.
    #:
    #: It is a media type and not a flag, and the difference is a hole that a
    #: test found: as a flag it said "anybody may claim this", so a spreadsheet
    #: plugin could declare that workbooks divide into `mpa/page` and write
    #: into the very table every citation of the corpus points at. As a media
    #: type it says what the thing IS — a page is what a PDF divides into — so
    #: the only manifest that may name it is one claiming `application/pdf`.
    #:
    #: This is the one place a media type is still written into the engine, and
    #: it replaced a dictionary that named the same one (`BUILTIN_SUBDIVISIONS`).
    #: The difference is what it asserts. The dictionary said the engine DOES
    #: this, which was a fact about a thread nobody had declared and which the
    #: graph could not see. This says what the type MEANS, which stays true
    #: however the pages come to be made — and it stops being needed the day
    #: the id can change.
    contributed: str = ""

    def __post_init__(self) -> None:
        if not self.target_kind:
            object.__setattr__(self, "target_kind", self.id)
        if self.storage is None:
            object.__setattr__(
                self, "storage",
                _in_items(self.id, subdivision=self.parent == FILE))
        if self.derived is None:
            object.__setattr__(self, "derived", GENERIC_DERIVED)


#: What separates a document from a directory in `files`.
#:
#: The tree keeps folders where it keeps files (`mpa_corpus.tree`), so the one
#: type whose table IS `files` enumerates both. Three kinds used to say this
#: for themselves in the derivation — `route.file`, `attr.regex`,
#: `attr.lookup` — which meant every other file-level step handed a folder to
#: whoever was downstream, and meant a step contributed by a PLUGIN could never
#: be excused: the list was of kind names, and a third party's kind is never in
#: it. Seen on the deployed instance (2026-08-28) as one permanent error per
#: file-level step per folder — the plugin asked the content door for the
#: folder's bytes and was answered 404, which is the door being right.
#:
#: Declared on the type, so the scheduler's candidates, the progress
#: denominator, the cost preview and the sample item a "try this step" picks
#: all read the same sentence.
_NOT_A_FOLDER = "{alias}.content_type != ?"

BUILTIN = (
    ContentType(
        id=FILE, parent=None, target_kind="document",
        name={"de": "Datei", "en-US": "File"},
        name_plural={"de": "Dateien", "en-US": "files"},
        citable=True, indexable=True, locator={},
        storage=ItemStorage(table="files", where=_NOT_A_FOLDER,
                            params=(tree.FOLDER,)),
    ),
    ContentType(
        # No `target_kind` and no `storage` of its own any more. It was the
        # word `page`, older than the type system, and a table named `pages`
        # whose ids the whole corpus cited. Both are gone for the reason the
        # crops' were: in `items` the discriminator is matched against
        # `items.type`, and 'page' is not 'mpa/page'.
        id=PAGE, parent=FILE,
        name={"de": "Seite", "en-US": "Page"},
        name_plural={"de": "Seiten", "en-US": "pages"},
        citable=True, indexable=True,
        # 1-based, as in the PDF viewer — the convention the whole tool cites in.
        locator={"page_no": "int"},
        # How it reads, for the model in its prompt and for a person in the
        # sources list. It had none, and the host filled the gap with a
        # hard-coded `S.{n}` beside every hit — the last line in the engine
        # that knew a part of a file is a page. A template says the same thing
        # in the one place the shape is already declared, and says it for
        # whoever asks: `pdf/figure` has carried the same one since the crops
        # became the plugin's, so the two spellings an answer used to mix
        # ("S.7" for a page, "S. 7" for a figure on it) are now one.
        label={"de": "S. {page_no}", "en-US": "p. {page_no}"},
        # The engine keeps neither the table nor the act — see `contributed`.
        contributed="application/pdf",
        # Drawable, and NOT a subject. Whoever claims PDFs draws a page on
        # request (`POST /media`), which is what lets one be visually embedded
        # and what a reader shows. It is not something the corpus describes:
        # a page is transcribed, and the drawing is how that happens. Both
        # halves of this line only became sayable when the facet was split —
        # before, admitting to the first meant being enrolled in the second.
        visual=VISUAL_DRAWN,
        described=False,
    ),
    ContentType(
        id=EVIDENCE, parent=UNDER_PART,
        name={"de": "Belegstelle", "en-US": "Evidence unit"},
        name_plural={"de": "Belegstellen", "en-US": "evidence units"},
        # Neither a hit of its own nor a place — see EVIDENCE. It has no
        # locator for the same reason: a unit sits where its part sits, and a
        # span of its own would be an address the engine would have to spell.
        citable=False, indexable=False, locator={},
        described=False,
    ),
    ContentType(
        id=PASSAGE, parent=UNDER_PART,
        name={"de": "Passage", "en-US": "Passage"},
        name_plural={"de": "Passagen", "en-US": "passages"},
        # Published and embedded, never a hit of its own — see PASSAGE. It
        # restates the page's words, so its row stays out of the keyword
        # index (`projection.indexed`) while the vector is made.
        citable=False, indexable=True, restates=True,
        # Its position among the passages of its part, 1-based: a word a
        # progress card can show ("Passage 3"), not an address a viewer opens.
        # The address is the part's, one level up.
        locator={"index": "int"},
        label={"de": "Passage {index}", "en-US": "passage {index}"},
        described=False,
    ),
    ContentType(
        id=ANALYSIS, parent=UNDER_PART,
        name={"de": "Tiefenlesung", "en-US": "Deep reading"},
        name_plural={"de": "Tiefenlesungen", "en-US": "deep readings"},
        # INDEXED, unlike an evidence unit: what the analysis says is not a
        # slice of text the part already publishes, it is what the picture
        # says and the text does not, so offering it to the keyword index is
        # not offering the same sentence twice. Not citable and with no
        # locator, for the reason EVIDENCE gives: a hit on one is reported at
        # the part it hangs under, and the part's address is the citation.
        citable=False, indexable=True, locator={},
        described=False,
    ),
)

_TYPES: dict[str, ContentType] = {}


def register(content_type: ContentType) -> None:
    """Add a type, or replace one under the same id. Replacing is allowed and
    is how a host overrides a built-in; a plugin registering over another
    plugin's id is a conflict the host refuses before it gets here."""
    _TYPES[content_type.id] = content_type


def reset() -> None:
    """Back to the built-ins — for tests, and for a host that reconfigures."""
    _TYPES.clear()
    for content_type in BUILTIN:
        _TYPES[content_type.id] = content_type


def get(type_id: str) -> ContentType:
    try:
        return _TYPES[type_id]
    except KeyError:
        raise LookupError(f"unknown content type {type_id!r}"
                          f" (have: {sorted(_TYPES)})") from None


def known(type_id: str) -> bool:
    return type_id in _TYPES


def all_types() -> list[ContentType]:
    return list(_TYPES.values())


#: Longest rendered citation place. A template comes from a third party and is
#: shown in a list; a label that pushes the report name off the row is a plugin
#: taking the interface over.
MAX_LABEL = 120


def render_locator(type_id: str, locator: dict | None,
                   lang: str | None = None) -> str:
    """Where an item sits, in words, according to the type that owns it.

    Returns "" for everything the owner has not said — a type without a
    template, a locator missing a field the template names, a template that is
    not a template. An empty answer is the caller's cue to fall back to its own
    rendering; half a label ("Blatt {sheet}" with the braces showing) is worse
    than none, and a raised exception from a third party's data string is worse
    than both.
    """
    if not known(type_id):
        return ""
    templates = get(type_id).label
    if not templates:
        return ""
    template = (templates.get(lang or "")
                or templates.get("de")
                or next(iter(templates.values()), ""))
    values = {str(k): v for k, v in (locator or {}).items()}
    try:
        rendered = template.format_map(values)
    except Exception:      # noqa: BLE001 — a manifest string, not our code
        return ""
    return rendered.strip()[:MAX_LABEL]


def numbered(type_id: str, locator: dict | None, number: int) -> bool:
    """Does this address NAME this number — is this "page 7", "sheet 3"?

    The question a person asks when they say "read me page 7", and the one the
    host cannot answer by itself: which field of an address is the number a
    person would say is read off the type's own DECLARATION, every field it
    called an `int`, rather than off a field name the host happens to know.

    It was `locator["page_no"] == n`, written out at both places that ask —
    the agent's read tool and the resolution of an evidence span onto a part —
    and it is the last thing in either that could only work for a report. A
    type whose address carries no number at all answers no to everything, and
    the caller falls back to the POSITION, which is the host's own answer and
    does not claim to be an address.
    """
    if not known(type_id) or not locator:
        return False
    declaration = get(type_id).locator
    if not isinstance(declaration, dict):
        return False
    for field, declared in declaration.items():
        if declared != "int":
            continue
        value = locator.get(field)
        if isinstance(value, bool):
            continue
        try:
            if int(value) == number:      # type: ignore[arg-type]
                return True
        except (TypeError, ValueError):
            continue
    return False


def target_kind(type_id: str) -> str:
    """What `step_results.target_kind` holds for items of this type."""
    return get(type_id).target_kind


def storage(type_id: str) -> ItemStorage:
    """Where items of this type are enumerated from."""
    return get(type_id).storage


def derived(type_id: str) -> DerivedStorage:
    """Where the rows a vision step writes about one of these items live."""
    return get(type_id).derived


def visual(type_id: str) -> str:
    """How the host gets a picture of one item of this type, "" for none.

    Unknown types answer "" rather than raising: this is asked while building
    an editor palette and while validating an edge, and a type whose plugin is
    momentarily unregistered must make a vision node un-connectable, not make
    the page fail.
    """
    return get(type_id).visual if known(type_id) else VISUAL_NONE


def is_visual(type_id: str) -> bool:
    return bool(visual(type_id))


def visual_types() -> list[str]:
    """Every registered type the host can get a PICTURE of.

    The answer changes when a plugin is enabled, which is the point: a node
    kind that reads this accepts a type nobody had written down when the kind
    was declared."""
    return [t.id for t in _TYPES.values() if t.visual]


def is_described(type_id: str) -> bool:
    """Is one of these a SUBJECT — something the corpus says things about?

    Narrower than `is_visual`, and the difference is a page: it can be drawn,
    and drawing it is how it gets transcribed rather than how it gets
    described. See `ContentType.described`."""
    return is_visual(type_id) and get(type_id).described


def described_types() -> list[str]:
    """Every registered type the describing and judging steps work on."""
    return [t.id for t in _TYPES.values() if t.visual and t.described]


def is_part(type_id: str) -> bool:
    """Is one of these a SUBDIVISION of a file?

    A file is divided into units and the units are what everything downstream
    works on: a PDF into pages, a picture into the one unit that is the whole
    file, a spreadsheet into its sheets. That was `mpa/page` for as long as
    there was one kind of file, and the whole page half of the catalogue said
    so in its input type.

    The test is structural and not a fourth flag: a part is a type that hangs
    directly off `mpa/file` and knows which file (`file_column`). `mpa/figure`
    is not one — it hangs off a page — and neither is `mpa/file`.
    """
    if not known(type_id):
        return False
    declared = get(type_id)
    return declared.parent == FILE and bool(declared.storage.file_column)


def part_types() -> list[str]:
    """Every registered subdivision. Changes when a plugin is enabled, which is
    the point."""
    return [t.id for t in _TYPES.values() if is_part(t.id)]


def retrievable(type_id: str) -> bool:
    """Does a vector over an item of this type reach a retrieval arm?

    One question, one answer: is its text indexed. Everything the corpus
    indexes is reachable — as a passage where it is one, through the picture
    entry point where it is not, and by the dense arm its type declares in
    either case.

    It used to be two rules ORed together — "hangs off a file" or "is a
    subject" — and the second half was there to let a crop's description be
    embedded although a crop is not a passage. That is a statement about which
    LEVEL a hit is offered at, not about which types are readable, and it now
    lives where it belongs (`is_passage`). What is left here is the fact that
    was always the real one.

    A type declared unindexable — a layout block, a part of a part nobody
    searches — can still be embedded, and read by nothing. That is a
    legitimate thing to want and a terrible thing to do by accident, so
    `graph.warnings` says it out loud.
    """
    return known(type_id) and get(type_id).indexable


def is_passage(type_id: str) -> bool:
    """Is an item of this type offered as a HIT IN ITS OWN RIGHT?

    The shallowest indexable level of a file is its passage level, and nothing
    below it is. A page hangs off the file and is one; a crop hangs off the
    page and is not; a cell under a sheet under a workbook is not. Searching
    two levels of the same file in one list offers the same statement twice —
    once as the page it is printed on, once as the description of the crop that
    sits there — and the deeper hit is the one that loses its context.

    That rule used to be spelled "hangs directly off a FILE", which is the same
    answer for every type that exists today and a different one for the first
    plugin that puts an indexable level between the file and its text. It is
    read off the registry either way, so a type a plugin contributes joins the
    corpus search the moment the plugin is configured — and a type that does
    not want to be a passage says so by declaring an indexable parent.
    """
    if not known(type_id):
        return False
    declared = get(type_id)
    if not declared.indexable or declared.parent is None:
        # The root is not a hit in a passage list. A file's own text is
        # assembled from its parts and read as a whole (`file_text`); offering
        # it beside them would return the report and the page it is on.
        return False
    parent = declared.parent
    if parent == UNDER_PART:
        # Declared to hang under whichever part its branch produced — which
        # is below the passage level by definition (see `UNDER_PART`), indexed
        # or not. Read off the declaration rather than resolved: the facet is
        # not a type, `known` says no to it, and "unknown parent" read as
        # "shallowest level" below — which would have offered an indexable
        # passage (`mpa/passage`) beside the part that already publishes its
        # every word, and a deep reading (`mpa/analysis`) as a hit of its own
        # with no address to open it at (both 2026-09-28).
        return False
    return not (parent != FILE and known(parent) and get(parent).indexable)


def passage_types() -> list[str]:
    """Every type a passage search looks in, sorted. Changes when a plugin is
    enabled, which is the point."""
    return sorted(t.id for t in _TYPES.values() if is_passage(t.id))


def is_item(type_id: str) -> bool:
    """Is one of these an ITEM — something inside a file rather than the file?

    What the projection publishes, what an embedding embeds, what a citation
    points at. The one question those steps actually have, and for a stage they
    asked it as two: `ANY_PART` for the text spine and `ANY_DESCRIBED` for the
    picture family, which is why there were two of each of those nodes.
    """
    return known(type_id) and get(type_id).parent is not None


def is_indexed_item(type_id: str) -> bool:
    """Is one of these something the corpus PUBLISHES — the question
    `store.item` actually has.

    `is_item` was standing in for it, and the two differ on exactly one kind of
    type: one that is an item but declares `indexable=False`. A layout block is
    the case that exists — a structural detail under the page, the whole point
    of which is that it is not a place a hit may land (`pdf/block`).

    The difference is not cosmetic, because `work.upstream_item_types` prefers
    a MAKER over a node that merely works on a type. Put a block producer
    between the divider and the projection, and the projection types as
    `pdf/block`: it publishes the text of paragraphs nothing can retrieve, the
    pages are never published at all, and the figure branch's own projection
    goes ambiguous because two item types now reach it. All three fall out of
    one word doing two jobs — the same split as `visual` / `described`, one
    level up.

    A step that wants a vector over an unindexable type has not lost anything
    it could USE: `retrievable` says in as many words that such a vector is
    read by nothing.
    """
    return is_item(type_id) and retrievable(type_id)


def item_types() -> list[str]:
    """Every registered type that is an item of a file."""
    return [t.id for t in _TYPES.values() if is_item(t.id)]


def ancestors(type_id: str) -> list[str]:
    """From the immediate parent up to the root. Cycles are broken rather than
    followed: a registry filled from manifests can contain one, and a walk that
    does not terminate is a worse failure than a short answer."""
    out: list[str] = []
    seen = {type_id}
    current = get(type_id).parent
    if current == UNDER_PART:
        # A facet, not a type: WHICH part is the branch's business and is not
        # knowable from the registry, so no part id goes into this list.
        #
        # `FILE` does, and it is not a guess. The facet says "under a part",
        # every part hangs directly off the file (`is_part`), so anything under
        # one is in a file no matter which branch it grew on. Returning nothing
        # said the opposite — that the type sits on no branch at all — and the
        # one caller reads exactly that as "no relation to follow": an edge
        # from `docgraph.assemble` (makes `mpa/evidence`) into `embed.evidence`
        # (works over `mpa/file`) is two file-level steps in a row, and it was
        # refused as if a page were feeding a spreadsheet step.
        return [FILE]
    while current is not None and current not in seen:
        seen.add(current)
        out.append(current)
        current = _TYPES[current].parent if current in _TYPES else None
    return out


def descends_from(type_id: str, ancestor: str) -> bool:
    return ancestor in ancestors(type_id)


def connectable(from_type: str, to_type: str) -> bool:
    """May a step producing `from_type` feed a step reading `to_type`?

    Yes when they are the same type, and yes across a parent/child boundary in
    either direction — the derivation knows how to cross one (a file's step
    waits for all its pages; a page's step waits for its file), and a boundary
    it does not bridge is structural rather than wrong.

    No when the two sit on DIFFERENT branches. A `pdf/page` and an `xlsx/sheet`
    are both parts of a file and neither contains the other, so there is no
    relation for the derivation to follow and every item on one side would
    arrive at nothing. That combination cannot happen while only the three
    built-ins exist, which is exactly why it needs a rule before plugins add a
    second branch — an edge that quietly never delivers an item is the hardest
    kind of broken graph to see.
    """
    if from_type == to_type:
        return True
    if not (known(from_type) and known(to_type)):
        # An unregistered type is a problem the caller reports as a problem;
        # it is not this function's business to invent a second complaint.
        return True
    return descends_from(from_type, to_type) or descends_from(to_type, from_type)


def unit(type_id: str | None, lang: str | None = None) -> str:
    """What SEVERAL items of this type are called, in one language.

    The word that goes beside `files.parts`. Falls back to the singular, and
    then to the id's local part — an unregistered type is not an error here,
    because a corpus may still hold the parts of a plugin somebody has since
    switched off, and "40 page" reads better than a crash on a listing.

    NO type is not an error either, and it is the ordinary state of a file the
    import has registered and nothing has divided yet: `files.part_type` is
    written by whoever divides, so it is NULL until then. This raised on the
    NULL, which took down the whole agent turn and not the one tool that asked
    — the same shape of failure `filename` had in `_resolve_file`.
    """
    if not type_id:
        return ""
    declared = _TYPES.get(type_id)
    if declared is None:
        return type_id.rsplit("/", 1)[-1]
    for names in (declared.name_plural, declared.name):
        if not names:
            continue
        found = (lang and names.get(lang)) or names.get("en-US")
        if found:
            return found
        if names:
            return next(iter(names.values()))
    return type_id.rsplit("/", 1)[-1]


def json() -> list[dict]:
    """The registry as the editor reads it — so a type a plugin contributes
    shows up with its own name rather than as a raw id the interface would have
    to have a translation for."""
    return [
        {
            "id": t.id,
            "parent": t.parent,
            "name": dict(t.name),
            "name_plural": dict(t.name_plural),
            "citable": t.citable,
            "indexable": t.indexable,
            "locator": dict(t.locator),
            "label": dict(t.label),
            "target_kind": t.target_kind,
            "visual": t.visual,
        }
        for t in _TYPES.values()
    ]


reset()
