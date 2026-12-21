"""Fabricate a corpus to develop against.

The real holdings are confidential customer PDFs and never leave the machine
they are on, so this branch develops against invented ones. This makes them:
real PDF files with real text layers, ingested through the real path, so what
comes out is a corpus the application cannot tell from a small genuine one.

    uv run python tools/fabricate_corpus.py --projects 12 --pages 6
    uv run python tools/fabricate_corpus.py --if-empty      # only when there is nothing
    uv run python tools/fabricate_corpus.py --reset         # throw it away first
    uv run python tools/fabricate_corpus.py --bare 0        # a tree under every one

A project is not a PDF. It is a unit of work with a MULTI-LEVEL tree below it
(`mpa_corpus.tree`), and what lies in a real one is the manuscript beside the
raw measurements beside the pictures beside the annexes — a `.tex` next to a
`.csv` next to a `.png`. So every project but the first `--bare` of them gets
such a tree, in three shapes. The ones left out stay a lone report on purpose:
that is what a bulk import of loose PDFs produces, and the surface has to look
right for that too.

Deliberately German content in the reports themselves: the search vocabulary,
the synonym rings and the metadata extraction are all German, and a corpus of
lorem ipsum would exercise none of it. The generator is seeded, so two runs
produce the same corpus and a bug found once can be found again.

It writes into the corpus THIS repository's `.env` configures, exactly as the
server would read it — seeding one database while the application serves
another is a confusing afternoon. `scripts/dev.sh` runs it with `--if-empty`
on the way up.
"""
from __future__ import annotations

import argparse
import random
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python" / "app"))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

# The invented files themselves; imported here by name because the share and
# directory-agent demos take them from this module.
from fabricate_files import (  # noqa: E402
    KUNDEN, SHAPES, TYPEN, VERFAHREN, WERKSTOFFE,
    _content, _layout, _make_pdf,
)

#: A blob directory this tool refuses to touch, whatever the flags say. It is
#: the default one, and on a machine that HAS the holdings it holds
#: confidential customer reports. Invented PDFs do not go in there,
#: and `--reset` most certainly does not delete it.
HOLDINGS = "Berichte-PDF"

#: How many projects stay a lone report — see the module docstring.
BARE = 2

#: How many projects hold PICTURES and no report at all. Two, because one is a
#: special case somebody will assume away and two is a shape. See
#: `_picture_project`.
PICTURE_PROJECTS = 2

# --- writing it into the corpus ----------------------------------------------

def _folder(conn, project_id: int, path: str, made: dict[str, int]) -> int | None:
    """The folder a path lies in, created on the way down — this tool's small
    copy of what the upload route does per request (`_ensure_folders`). Returns
    None for a file that sits at the project's root."""
    from mpa_corpus import tree

    parent_id = None
    walked = ""
    for segment in path.split("/")[:-1]:
        walked = f"{walked}/{segment}" if walked else segment
        if walked not in made:
            made[walked] = tree.add_folder(conn, project_id, segment, parent_id)
        parent_id = made[walked]
    return parent_id


def _fill_tree(conn, rng: random.Random, project_id: int, meta: dict,
               shape: str, with_scan: bool = False, publish: str = "") -> int:
    """Put one project's tree beside its report. Does NOT commit.

    Placement is asked and not assumed, exactly as in `api_upload_file`: a
    provider says whether it takes a file of this type and size, and its id is
    what the row records. Today one provider is registered and takes
    everything — writing it this way is what makes these files route through a
    storage plugin the day one is registered."""
    from mpa_corpus import storage, tree

    paths = _layout(rng, shape, meta, with_scan=with_scan)
    folders: dict[str, int] = {}
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for path in paths:
        data, content_type = _content(rng, meta, path)
        name = path.rsplit("/", 1)[-1]
        provider = storage.place(content_type, len(data), name)
        if provider is None:            # no provider is registered at all
            raise SystemExit("no storage provider accepted "
                             f"{path} ({content_type})")
        # The key stays readable and collision-free: project, then the path
        # inside it — the same key the upload route writes.
        ref = f"p{project_id}/{path}"
        provider.put(ref, data)
        file_id = tree.add_file(
            conn, project_id, name=name, content_type=content_type,
            storage_plugin=provider.id, storage_ref=ref,
            parent_id=_folder(conn, project_id, path, folders),
            filename=name, file_size=len(data), state="ready",
            inserted_at=now)
        if content_type == "application/pdf":
            # An annex is a report too: divided now, so it is searchable now.
            # A fabricated corpus is meant to be looked at, not to wait for a
            # pipeline run — so this tool acts as the divider, through the same
            # door a plugin uses (`items.make`).
            _divide(conn, file_id, data, publish)
    return len(paths)


def _divide(conn, file_id: int, data: bytes, publish: str = "") -> int:
    """Give a PDF the pages its claimant would give it.

    The engine stopped opening PDFs on 2026-08-24 — dividing a file belongs to
    whoever claims its kind (`plugins.subdivides`), and for a report that is
    the PDF plugin. A fabricator is a producer like any other, so it reads the
    file itself and hands the parts to the one door an item comes into being
    through. `step_key` names this tool, so nothing later mistakes these pages
    for the work of a graph node.

    `publish` is whose projection the text goes into — the page branch's
    `store.item` of the seeded pipeline (`work.projection_step`), exactly what
    the PDF plugin's divider is handed. A row under no step is one no data
    state reads since 2026-08-26 (`shared.scope_sql` takes no empty key), so a
    corpus divided without it is listed, opens, and answers every search with
    nothing.
    """
    from mpa_pdf_plugin import engine

    from mpa_corpus import content, items

    entries = []
    with engine.open(data) as doc:
        for number in range(doc.page_count):
            text = doc.page(number).text().replace("\x00", "").strip()
            if text:
                entries.append({"text": text, "ordinal": number + 1,
                                "locator": {"page_no": number + 1}})
    if not entries:
        return 0
    return len(items.make(conn, type_id=content.PAGE, file_id=file_id,
                          file_version=1, step_key="fabricate", entries=entries,
                          publish_step=publish))


#: What a picture project holds: the pictures somebody photographed on the
#: bench, and a note. No report — which is the whole point of having one.
#:
#: A real MPA holding has these: a series of shots from a session, dropped into
#: a folder, described later. Before the image plugin they were files with a
#: generic icon and no content at all; a development corpus without one cannot
#: show the difference the plugin makes, and cannot catch the case where a
#: project has no PDF in it to fall back on.
PICTURE_SERIES = [
    "schliffbilder/naht-quer-50x.png",
    "schliffbilder/naht-quer-200x.png",
    "schliffbilder/wärmeeinflusszone-200x.jpg",
    "bruchflächen/probe-03-rasterelektronen.jpg",
    "diagramme/kraft-weg.png",
    "notizen.md",
]


def _picture_project(conn, rng: random.Random, meta: dict) -> str:
    """A project that is a set of PICTURES, with no report in it.

    Its primary file is an image, which is the case the interface had no
    example of: a project's primary has always been a PDF, so "open the
    project" has always meant "open the reader". Here it means the image
    plugin's viewer, and a citation from it names the file and no page —
    because there is no page.
    """
    from mpa_corpus import storage, tree

    name = f"Bildreihe {meta['mpa_no']} — {meta['verfahren']}, {meta['werkstoff']}"
    project_id = tree.create_project(conn, name)
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    folders: dict[str, int] = {}
    primary = None
    for path in PICTURE_SERIES:
        data, content_type = _content(rng, meta, path)
        leaf = path.rsplit("/", 1)[-1]
        provider = storage.place(content_type, len(data), leaf)
        if provider is None:
            raise SystemExit(f"no storage provider accepted {path}")
        ref = f"p{project_id}/{path}"
        provider.put(ref, data)
        file_id = tree.add_file(
            conn, project_id, name=leaf, content_type=content_type,
            storage_plugin=provider.id, storage_ref=ref,
            parent_id=_folder(conn, project_id, path, folders),
            filename=leaf, file_size=len(data), state="ready", inserted_at=now)
        if primary is None and content_type.startswith("image/"):
            primary = file_id
    tree.set_primary(conn, project_id, primary)
    conn.commit()
    return f"{name}: {len(PICTURE_SERIES)} files, no report"


def _load_plugins() -> None:
    from backend.services import corpus

    corpus.configure()
    # And the plugins, before anything here touches a pipeline. Two reasons,
    # and the first is the expensive one:
    #
    #   * The first read of the corpus SEEDS the default pipeline, and the seed
    #     draws one branch per part type an enabled plugin produces. The
    #     registry is per process, so a tool that never loaded it draws a bare
    #     file lane and `ensure_seeded` keeps that for good.
    #   * Nothing can be ingested at all without one: `claimant_of` decides
    #     what may come through the door, and a blob nobody claims is refused.
    #
    # Never raises, exactly as at the host's own start — a plugin that is down
    # is a state with a reason, not a reason to abandon the seeding.
    states = corpus.load_plugins()
    if not states:
        print("no plugins configured (MPA_PLUGINS) — nothing will be"
              " ingested, and the default pipeline would be drawn without"
              " branches", file=sys.stderr)


def _publish_step(conn) -> str:
    # Whose projection the pages' text goes into. The seeded pipeline has one
    # `store.item` per part type a plugin produces; the divider below writes
    # its rows in that step's name, as the plugin's own divider would, so the
    # corpus is searchable under the live data state and not under nobody's.
    from mpa_corpus import content, graph, work

    publish = work.projection_step(graph.active_pipeline(conn), content.PAGE)
    if not publish:
        print("the seeded pipeline publishes no pages (no PDF plugin"
              " reachable?) — the fabricated text will not be searchable",
              file=sys.stderr)
    return publish


def _report_meta(rng: random.Random) -> dict:
    werkstoff = rng.choice(WERKSTOFFE)
    verfahren = rng.choice(VERFAHREN)
    return {
        "mpa_no": f"{rng.randint(8000, 9999)}{rng.randint(10, 99)}",
        "doc_type": rng.choice(TYPEN),
        "title": f"Untersuchung von {verfahren}-Verbindungen an {werkstoff}",
        "kunde": rng.choice(KUNDEN),
        "werkstoff": werkstoff,
        "verfahren": verfahren,
        "jahr": rng.randint(1998, 2025),
    }


def _picture_meta(rng: random.Random) -> dict:
    werkstoff = rng.choice(WERKSTOFFE)
    verfahren = rng.choice(VERFAHREN)
    return {
        "mpa_no": f"{rng.randint(8000, 9999)}{rng.randint(10, 99)}",
        "doc_type": "Bildreihe", "kunde": rng.choice(KUNDEN),
        "title": f"Bildreihe {verfahren} an {werkstoff}",
        "werkstoff": werkstoff, "verfahren": verfahren,
        "jahr": rng.randint(2018, 2025),
    }


def _report_project(conn, rng: random.Random, blobs, n: int, pages: int,
                    bare: int, publish: str) -> str:
    """The `n`-th report, ingested and divided, with a tree beside it unless
    it is one of the first `bare`; the line that says what was made."""
    from mpa_corpus.executors import ingest

    meta = _report_meta(rng)
    verfahren = meta["verfahren"]
    name = (f"{meta['mpa_no']}_{meta['doc_type']}_"
            f"{verfahren.replace(' ', '-')}_{meta['jahr']}.pdf")
    how_many = max(1, pages + rng.randint(-2, 2))
    data = _make_pdf(Path(name), rng, how_many, meta)
    blobs.put(name, data)
    result = ingest.register_file(conn, name, data)
    if result == "neu":
        file_id = conn.execute(
            "SELECT id FROM files WHERE storage_ref = ?", (name,)
        ).fetchone()[0]
        _divide(conn, int(file_id), data, publish)
    line = f"{name}: {result} ({how_many} pages"
    if result == "neu" and n > bare:
        # `register_file` answers with a status, not an id. The project is
        # the one it has just built around this file, and the storage key
        # is what that call itself treats as the unique key.
        project_id = conn.execute(
            "SELECT project_id FROM files WHERE filename = ?",
            (name,)).fetchone()[0]
        shape = SHAPES[(n - bare - 1) % len(SHAPES)]
        # The first tree gets the oversized grey scan, and only it.
        with_scan = (n == bare + 1)
        line += f", {shape} tree of "
        grown = _fill_tree(conn, rng, int(project_id), meta, shape,
                           with_scan, publish)
        line += f"{grown} files"
    return line + ")"


def fabricate(projects: int, pages: int, seed: int, bare: int = BARE,
              picture_projects: int = PICTURE_PROJECTS,
              group: str = "Allgemein") -> list[str]:
    from backend.data import connect, get_blobs

    _load_plugins()
    rng = random.Random(seed)
    blobs = get_blobs()
    conn = connect()
    publish = _publish_step(conn)
    made = []
    for n in range(1, projects + 1):
        made.append(_report_project(conn, rng, blobs, n, pages, bare, publish))
        conn.commit()
    for n in range(picture_projects):
        made.append(_picture_project(conn, rng, _picture_meta(rng)))
    made.append(_scope_projects(conn))
    made.append(_teach_pipeline(conn))
    made.append(_into_group(conn, group))
    conn.close()
    return made


def _scope_projects(conn) -> str:
    """Every project made here, analysed at the lowest configured level.

    The ingest door makes a project without a scope (`aspects` NULL: nobody
    chose), and against a graph whose steps declare levels nothing gated runs
    for it — the attribute steps below would find no file and the filter bar
    would stay empty. A person creating a project picks a scope; this picks the
    cheapest one, the way the first screen of the scope picker reads.
    """
    from mpa_corpus import aspects, graph, tree

    lowest = aspects.configured_levels(conn, graph.SEED_LEVELS)[0]["id"]
    unscoped = [int(r[0]) for r in conn.execute(
        "SELECT id FROM projects WHERE aspects IS NULL AND group_id IS NULL"
        " AND private = 0")]
    files = sum(tree.set_project_aspects(conn, pid, [lowest]) for pid in unscoped)
    conn.commit()
    return f"{len(unscoped)} project(s) scoped to {lowest!r} ({files} files)"


def _into_group(conn, name: str) -> str:
    """Every project made here, into the group `name`. The engine knows no
    groups and makes its projects without one, and there is no default group
    to catch them (2026-11-13): a project without a group is nobody's. A
    fresh database gets its first group the way the backend's start makes it
    (`access.ensure_groups`)."""
    from backend.data import access
    from backend.i18n import DEFAULT, t

    access.ensure_groups(conn, t("groups.first_name", DEFAULT))
    gid = access.group_by_name(conn, name)
    if gid is None:
        raise SystemExit(f"no group named {name!r} — create it, or pass --group")
    moved = conn.execute("UPDATE projects SET group_id = ? WHERE group_id IS NULL"
                         " AND private = 0", (gid,)).rowcount
    conn.commit()
    return f"{moved} project(s) put into the group {name!r}"



# --- The archive's own vocabulary ---------------------------------------------
#
# What a file's NAME means is not the engine's business any more (2026-08-21):
# it is the parameters of two pipeline nodes, and every deployment fills them
# in for its own archive. This is the MPA's fill-in — here, in a tool that
# invents MPA reports, rather than in a package that must not know what an
# Abschlussbericht is.
#
# Read them in the editor next to the graph: they are ordinary rows in an
# ordinary form, and the order is the meaning (Abschlussbericht before
# Bericht, or every final report reads as a report).

FILENAME_PATTERNS = [
    {"pattern": r"^(?P<mpa_no>\d{4,10}[A-Z]?)[_ ]", "field": "", "value": ""},
    {"pattern": r"(?i)abschlu[ßs]+bericht", "field": "doc_type",
     "value": "Abschlussbericht"},
    {"pattern": r"(?i)masterarbeit", "field": "doc_type", "value": "Masterarbeit"},
    {"pattern": r"(?i)bachelorarbeit", "field": "doc_type",
     "value": "Bachelorarbeit"},
    {"pattern": r"(?i)diplomarbeit", "field": "doc_type", "value": "Diplomarbeit"},
    {"pattern": r"(?i)studienarbeit", "field": "doc_type", "value": "Studienarbeit"},
    {"pattern": r"(?i)projektarbeit", "field": "doc_type", "value": "Projektarbeit"},
    {"pattern": r"(?i)bericht|report", "field": "doc_type", "value": "Bericht"},
    # A year, but not one cut out of a longer number: the AiF number 20477N
    # must not become 2047.
    #
    # The group is `year` and not `year_guess`: since 2026-08-25 the year is a
    # field WITHOUT a column (`files.year_guess` is gone), and
    # `store.attributes` projects only registered fields into
    # `file_field_values`. A rule writing the old name still lands in
    # `file_attributes` with its provenance and is then projected nowhere, so
    # `jahr:` matches nothing and nothing says why.
    {"pattern": r"(?<!\d)(?P<year>(?:19|20)\d{2})(?!\d)", "field": "",
     "value": ""},
    {"pattern": r"^\d+[A-Z]?[_ ]+(?P<title_guess>.+)$", "field": "", "value": ""},
]

#: A title is what is LEFT once the type word and the date are gone — the one
#: thing a capture group cannot express.
FILENAME_CLEANUP = [
    {"field": "title_guess", "pattern": r"\.pdf$", "replace": " "},
    {"field": "title_guess",
     "pattern": r"abschlu[ßs]+bericht|bericht|report|masterarbeit"
                r"|bachelorarbeit|diplomarbeit|studienarbeit|projektarbeit",
     "replace": " "},
    {"field": "title_guess", "pattern": r"(19|20)\d{2}([-_.]\d{2}){0,2}",
     "replace": " "},
]

#: What a document type is CALLED and what it looks like — rows of the
#: `vocabulary` table, which is where a per-value icon is configured (see
#: `mpa_corpus.fields.values`). Two of them carry one, so the demo shows both
#: states: a value with a mark and a value without.
_ICON_THESIS = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
    'stroke-linejoin="round"><path d="M22 10v6M2 10l10-5 10 5-10 5z"/>'
    '<path d="M6 12v5c3 3 9 3 12 0v-5"/></svg>'
)
_ICON_REPORT = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
    'stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12'
    'a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M8 13h8M8 17h5"/></svg>'
)
DOC_TYPE_VOCABULARY = [
    ("Abschlussbericht", "Abschlussbericht", _ICON_REPORT),
    ("Bericht", "Bericht", _ICON_REPORT),
    ("Masterarbeit", "Masterarbeit", _ICON_THESIS),
    ("Studienarbeit", "Studienarbeit", _ICON_THESIS),
]


def _teach_pipeline(conn) -> str:
    """Fill in the attribute nodes of the active pipeline, and run them.

    Two separate things, and the second one deserves the note. Filling in the
    rules is configuration a deployment does once. RUNNING them is the
    scheduler's job — and this instance starts with `MPA_ANALYSIS_WORKER=0`,
    because analysis needs models. These three steps need none, so the tool
    plays scheduler for them rather than handing over a demo whose filter bar
    is empty. Nothing about WHEN the platform itself derives changes.
    """
    from mpa_corpus import graph, runner, work

    conn.executemany(
        "INSERT OR REPLACE INTO vocabulary (group_name, abbreviation, label,"
        " icon) VALUES ('Dokumenttyp',?,?,?)", DOC_TYPE_VOCABULARY)

    p = graph.active_pipeline(conn)
    rules = {"attr.regex": {"patterns": FILENAME_PATTERNS,
                            "cleanup": FILENAME_CLEANUP},
             "attr.lookup": {}}
    nodes = [dict(n) for n in p["nodes"]]
    touched = False
    for node in nodes:
        if node["kind"] in rules and not node["params"]:
            node["params"] = rules[node["kind"]]
            touched = True
    if touched:
        graph.save_graph(conn, p["id"], nodes, p["edges"])
        conn.commit()
        p = graph.get_pipeline(conn, p["id"])

    done = 0
    # In this order, not in the order the graph happens to come out of the
    # database: the projection has nothing to project until the two steps
    # before it have spoken. The scheduler has no such problem — it picks by
    # pending work and comes back — but this runs each step once.
    for kind in ("attr.regex", "attr.lookup", "store.attributes"):
        node = next((n for n in p["nodes"] if n["kind"] == kind), None)
        if node is None:
            continue
        active = kind == "store.attributes"
        while True:
            items = work.next_items(conn, p, node, 200, active=active)
            if not items:
                break
            runner.run(conn, p, node, items)
            done += len(items)
        conn.commit()
    typed = conn.execute(
        "SELECT COUNT(*) FROM files WHERE doc_type IS NOT NULL").fetchone()[0]
    return (f"attributes: {done} steps run, {typed} files carry a document type"
            f" (rules in the pipeline, not in the code)")


def _held() -> int:
    """How many files the configured corpus already holds."""
    from backend.data import connect
    conn = connect()
    try:
        return int(conn.execute("SELECT count(*) FROM files").fetchone()[0])
    finally:
        conn.close()


def _refuse_holdings() -> None:
    """Never invent files into the holdings directory.

    The default blob directory is `Berichte-PDF`, and on a machine that has the
    real corpus that holds confidential customer reports. Fabricating
    into it would mix invented PDFs among them, where nothing afterwards can
    tell the two apart. So the tool refuses and says which variable to set —
    `scripts/dev.sh` sets it in the .env it writes."""
    from backend.data.store import config
    if config.BLOB_BACKEND == "local" \
            and Path(config.BLOB_DIR).resolve().name == HOLDINGS:
        raise SystemExit(
            f"refusing to fabricate into {config.BLOB_DIR} — that is the"
            " holdings directory. Set MPA_BLOB_DIR (e.g. data/dev-berichte)"
            " or run scripts/dev.sh, which writes it into .env")


def _reset() -> None:
    """Throw the development corpus away — the index file and the blobs.

    Only ever the local pair, and never the holdings directory. A tool that
    deletes should be unable to delete the one thing that matters, rather than
    merely unlikely to."""
    from backend.data.store import config
    if config.DB_BACKEND != "sqlite" or config.BLOB_BACKEND != "local":
        raise SystemExit("--reset: only for the local pair"
                         f" (sqlite + local blobs), not {config.DB_BACKEND}"
                         f" + {config.BLOB_BACKEND}")
    blobs = Path(config.BLOB_DIR).resolve()
    if blobs.name == HOLDINGS:
        raise SystemExit(f"--reset: {blobs} is the holdings directory —"
                         " point MPA_BLOB_DIR somewhere else first")
    index = Path(config.SQLITE_PATH)
    for extra in ("", "-wal", "-shm"):
        Path(str(index) + extra).unlink(missing_ok=True)
    if blobs.is_dir():
        for entry in sorted(blobs.iterdir()):
            # A key holds a path since a project has a tree (`p12/bilder/…`),
            # so the store has directories in it and unlinking files is not
            # enough to leave an empty one behind.
            if entry.is_dir():
                shutil.rmtree(entry)
            elif entry.is_file():
                entry.unlink()
    print(f"reset: {index} and the contents of {blobs} are gone")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--projects", type=int, default=12,
                    help="how many reports to invent")
    ap.add_argument("--pages", type=int, default=6,
                    help="pages per report, give or take two")
    ap.add_argument("--bare", type=int, default=BARE,
                    help="how many projects stay a lone report, with no tree"
                         " of sources, measurements and pictures below it")
    ap.add_argument("--picture-projects", type=int, default=PICTURE_PROJECTS,
                    help="how many extra projects hold PICTURES and no report"
                         " — what the image plugin turns into described,"
                         " searchable content")
    ap.add_argument("--group", default="Allgemein",
                    help="the group the fabricated projects go into, by name")
    ap.add_argument("--seed", type=int, default=20260821,
                    help="same seed, same corpus")
    ap.add_argument("--if-empty", action="store_true",
                    help="do nothing when the corpus already holds files")
    ap.add_argument("--reset", action="store_true",
                    help="delete the local index and blobs first")
    args = ap.parse_args()

    # The same .env the server reads (backend/cli.py), so this seeds the corpus
    # the application will serve rather than a second one beside it.
    from backend.cli import _load_dotenv
    _load_dotenv()

    _refuse_holdings()

    if args.reset:
        _reset()
    elif args.if_empty:
        held = _held()
        if held:
            print(f"corpus already holds {held} files — nothing fabricated")
            return 0

    made = fabricate(args.projects, args.pages, args.seed, args.bare,
                     args.picture_projects, args.group)
    for line in made:
        print(" ", line)
    print(f"\n{len(made)} reports fabricated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
