"""Does the product still work, against a corpus the real ingest built?

The unit suites test each surface against fixtures they wrote themselves. This
walks the whole product against a corpus that came in through
`tools/fabricate_corpus.py` — real PDFs, the real ingest path, the real
division into pages — and asks the questions a person would ask on the first
day after a schema change: is it in the projects list, is it in the document
list, does the search find a German word in it, does the division show what was
read, does a byte come out of the one endpoint that serves bytes.

That difference has already paid for itself: a `Content-Disposition` header
carrying `Reibrührschweißen` cannot be encoded as HTTP at all, and every unit
test in the suite used ASCII names.

    export MPA_SQLITE_PATH=<corpus>/mpa.db MPA_BLOB_DIR=<corpus>/blobs
    uv run python tools/fabricate_corpus.py --projects 8 --pages 5
    uv run python python/app/tests/e2e/api_surface.py

Every expected count is read from the corpus itself, so any fabricated size
works. Not part of `pytest` on purpose: it wants a corpus that already exists,
and the suite must stay hermetic. It writes nothing but the account it signs in
with, so it can be run again on the same corpus.
"""
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import unquote

REPO = Path(__file__).resolve().parents[4]
CREDS = {"username": "admin", "password": "hunter2hunter2"}
PDF = "application/pdf"
FOLDER = "inode/directory"
TERM = "Kerbschlagarbeit"
UMLAUT_TERM = "Reibrührschweißen"

ok = fail = skipped = 0


def check(label, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  ok    {label} {extra}")
    else:
        fail += 1
        print(f"  FAIL  {label} {extra}")


def skip(label, why):
    """A check whose subject the corpus does not hold — said, never counted as
    passed."""
    global skipped
    skipped += 1
    print(f"  skip  {label} ({why})")


def _corpus_from_environment() -> None:
    """Refuse to guess the corpus. The repository's own `data/` is somebody's
    development index; a walk that signs in and reads must be pointed at a
    fabricated one on purpose. The workers stay off — this measures the
    surface, not the scheduler."""
    missing = [k for k in ("MPA_SQLITE_PATH", "MPA_BLOB_DIR")
               if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"set {' and '.join(missing)} to a fabricated corpus"
                         " (see the module docstring)")
    for flag in ("MPA_ANALYSIS_WORKER", "MPA_EVAL_WORKER"):
        os.environ[flag] = "0"
    sys.path.insert(0, str(REPO / "python" / "app"))


def _scalar(conn, sql, *params):
    return conn.execute(sql, params).fetchone()[0]


def _flatten(nodes):
    for node in nodes:
        yield node
        yield from _flatten(node.get("children") or [])


def _sign_in(c) -> dict:
    """Everything needs a sign-in (2026-10-15); the first account of an empty
    instance is the global admin, and an account reads in one group."""
    print("\n-- signing in --")
    closed = c.get("/api/projects")
    check("the API refuses a visitor without a session",
          closed.status_code == 401, f"({closed.status_code})")
    if c.post("/api/auth/register", json=CREDS).status_code != 200:
        assert c.post("/api/auth/login", json=CREDS).status_code == 200, \
            "cannot sign in"
    me = c.get("/api/auth/me").json()
    check("the first account is the global admin", me.get("isAdmin") is True)
    check("it reads in a group", me.get("group") is not None,
          f"(group {me.get('group')})")
    return me


def _report_project(conn, projects: list[dict]) -> dict:
    """The listed project whose primary file is a report, with the most files
    beside it — a tree with folders, not a lone PDF."""
    reports = [p for p in projects if p["primary_file_id"] is not None
               and _scalar(conn, "SELECT content_type FROM files WHERE id = ?",
                           p["primary_file_id"]) == PDF]
    assert reports, "the corpus holds no project with a report as its primary"
    return max(reports, key=lambda p: p["file_count"])


def check_projects(c, conn, me) -> dict:
    print("\n-- the corpus as projects --")
    r = c.get("/api/projects").json()
    expected = _scalar(conn, "SELECT COUNT(*) FROM projects WHERE private = 0"
                       " AND group_id = ?", me["group"])
    check("projects listed", r["total"] == expected,
          f"({r['total']} of {expected})")
    check("every project names its primary file",
          all(p["primary_file_id"] is not None for p in r["projects"]))
    project = _report_project(conn, r["projects"])
    pid = project["id"]
    tree = c.get(f"/api/projects/{pid}").json()["tree"]
    files = [n for n in _flatten(tree) if not n["is_folder"]]
    held = _scalar(conn, "SELECT COUNT(*) FROM files WHERE project_id = ?"
                   " AND content_type <> ?", pid, FOLDER)
    check("its tree holds every file of the project", len(files) == held,
          f"({len(files)} of {held} in {project['name']})")
    primary = next((n for n in files if n["id"] == project["primary_file_id"]),
                   None)
    check("the primary file is in its tree", primary is not None,
          f"({primary and primary['path']})")
    stored = _scalar(conn, "SELECT storage_plugin FROM files WHERE id = ?",
                     project["primary_file_id"])
    check("the file knows who stores it",
          bool(stored) and primary is not None
          and primary["storage_plugin"] == stored, f"({stored})")
    level = c.get(f"/api/projects/{pid}/children").json()["nodes"]
    check("the tree reads one level at a time",
          [n["id"] for n in level] == [n["id"] for n in tree],
          f"({len(level)} entries at the root)")
    return project


def _year_in(name: str) -> str | None:
    found = re.search(r"(?<!\d)((?:19|20)\d{2})(?!\d)", name)
    return found.group(1) if found else None


def check_facts(conn, doc) -> None:
    """Metadata is no column parsed at ingest any more: it is derived by the
    pipeline's filename rule (`attr.regex`) and a document row shows the
    facts its data state declares (`facts`). A fabricated report carries its
    number and its year in its name, and the seeded pipeline shows both."""
    label = "metadata derived from the filename"
    if not _scalar(conn, "SELECT COUNT(*) FROM file_field_values"):
        skip(label, "the corpus holds no derived attribute: no file of it is"
                    " in an analysis scope, so the filename rule never ran")
        return
    year = _year_in(doc["filename"])
    number = doc["filename"].split("_", 1)[0]
    shown = [f["value"] for f in doc["facts"]]
    check(label, year is not None and year in shown and number in shown,
          f"(number {number} and year {year} in {shown})")


def check_documents(c, conn, me, file_id) -> None:
    print("\n-- the documents surface --")
    d = c.get("/api/admin/documents").json()
    expected = _scalar(
        conn, "SELECT COUNT(*) FROM files f JOIN projects p"
        " ON p.id = f.project_id WHERE f.content_type <> ? AND p.private = 0"
        " AND p.group_id = ?", FOLDER, me["group"])
    check("documents listed (every file, no folder)", d["total"] == expected,
          f"({d['total']} of {expected})")
    doc = next((x for x in d["documents"] if x["id"] == file_id), None)
    assert doc is not None, f"file {file_id} is not in the documents list"
    row = conn.execute("SELECT storage_ref, content_version FROM files"
                       " WHERE id = ?", (file_id,)).fetchone()
    parts = _scalar(conn, "SELECT COUNT(*) FROM items WHERE file_id = ?"
                    " AND type = ? AND file_version = ?", file_id,
                    doc["part_type"], row["content_version"])
    check("part count recorded", doc["parts"] > 0 and doc["parts"] == parts,
          f"({doc['parts']} {doc['part_type']}, {parts} in the index)")
    check("text pages indexed", 0 < doc["text_pages"] <= doc["parts"],
          f"({doc['text_pages']})")
    check("storage_ref exposed", doc["storage_ref"] == row["storage_ref"],
          doc["storage_ref"])
    check_facts(conn, doc)


def _hit_is_its_item(conn, hit) -> tuple[bool, str]:
    """The address a hit carries names a row of the index, and the text
    published for that item holds the word searched for."""
    item = conn.execute("SELECT file_id, file_version, type, locator FROM items"
                        " WHERE id = ?", (hit["item_id"],)).fetchone()
    if item is None:
        return False, "(no such item)"
    text = " ".join(r[0] for r in conn.execute(
        "SELECT text FROM item_text WHERE item_type = ? AND item_id = ?",
        (hit["item_type"], hit["item_id"])))
    same = (item["file_id"] == hit["file_id"]
            and item["file_version"] == hit["file_version"]
            and item["type"] == hit["item_type"]
            and json.loads(item["locator"] or "null") == hit["locator"])
    return same and TERM.lower() in text.lower(), str(hit["locator"])


def check_search(c, conn) -> dict:
    print("\n-- search --")
    s = c.get("/api/search", params={"q": TERM, "limit": 5}).json()
    hits = s.get("hits") or []
    check("full text finds a term", len(hits) > 0, f"({len(hits)} hits)")
    if hits:
        hit = hits[0]
        page = (hit.get("locator") or {}).get("page_no")
        check("a hit is page-precise", isinstance(page, int) and page > 0,
              f"(page {page})")
        check("a hit names its file", bool(hit.get("filename")),
              hit.get("filename"))
        check("a hit carries its storage ref", "storage_ref" in hit)
        check("a hit names the project it opens in",
              hit.get("project_id") is not None, f"({hit.get('project_name')})")
        # A hit is an item, and it says which one — the file, the generation
        # those bytes were, the item and its locator.
        check("a hit carries its address",
              bool(hit.get("item_type")) and hit.get("item_id") is not None
              and hit.get("file_version") is not None,
              f"({hit.get('item_type')} {hit.get('item_id')},"
              f" generation {hit.get('file_version')})")
        same, where = _hit_is_its_item(conn, hit)
        check("its address is the item that holds the word", same, where)
    s2 = c.get("/api/search", params={"q": UMLAUT_TERM, "limit": 5}).json()
    hits2 = s2.get("hits") or []
    check("umlauts and ß survive the index", len(hits2) > 0,
          f"({len(hits2)} hits)")
    assert hits2, f"nothing to open: {UMLAUT_TERM} found nothing"
    return hits2[0]


def _media(c, hit) -> None:
    """A page raster was `/api/page-image`, drawn by the core. The core opens
    no file any more: a page is drawn by the plugin that owns its type, behind
    the one media door. In-process there is no plugin to ask unless
    `MPA_PLUGINS` names one, and then the door must say so — no view of this
    kind — rather than fail."""
    from backend.services.corpus import plugins
    from mpa_corpus import plugins as contract

    url = f"/api/items/{hit['item_type']}/{hit['item_id']}/media"
    r = c.get(url, params={"dpi": 60})
    drawer = contract.owner_of_type(hit["item_type"])
    if drawer and drawer in plugins.addresses():
        check("a page renders", r.status_code == 200
              and r.headers.get("content-type", "").startswith("image/"),
              f"({r.status_code}, {len(r.content)} bytes by {drawer})")
    else:
        check("with no plugin to draw it, a page is refused as having no view",
              r.status_code == 404, f"({r.status_code})")


def check_reading(c, hit) -> None:
    print("\n-- what the analysis saw --")
    h = c.get(f"/api/files/{hit['file_id']}/hierarchy").json()
    part = next((i for i in h.get("items") or []
                 if i["id"] == hit["item_id"]), None)
    check("the division lists the page the hit names", part is not None,
          f"({part and part['place']})")
    readings = [r for r in (part or {}).get("readings") or [] if r["indexed"]]
    check("the page carries an indexed reading", bool(readings),
          f"({readings and readings[0]['step_label']})")
    if readings:
        full = c.get(f"/api/items/{hit['item_type']}/{hit['item_id']}/text",
                     params={"step_key": readings[0]["step_key"]})
        check("the reading opens in full, with the word in it",
              full.status_code == 200
              and UMLAUT_TERM in full.json().get("text", ""),
              f"({full.status_code}, {full.json().get('chars')} chars)")
    _media(c, hit)


def check_bytes(c, conn, file_id) -> None:
    print("\n-- the one way to a byte --")
    size = _scalar(conn, "SELECT file_size FROM files WHERE id = ?", file_id)
    content = c.get(f"/api/content/{file_id}")
    check("content endpoint serves the file", content.status_code == 200
          and len(content.content) == size and content.content[:4] == b"%PDF",
          f"({len(content.content)} of {size} bytes)")
    name = _scalar(conn, "SELECT name FROM files WHERE id = ?", file_id)
    told = re.search(r"filename\*=UTF-8''([^;]+)",
                     content.headers.get("Content-Disposition", ""))
    check("an umlaut name survives the header",
          told is not None and unquote(told.group(1)) == name,
          f"({told and unquote(told.group(1))})")
    ranged = c.get(f"/api/content/{file_id}", headers={"Range": "bytes=0-99"})
    check("ranged read works", ranged.status_code == 206
          and ranged.content == content.content[:100]
          and ranged.headers.get("Content-Range") == f"bytes 0-99/{size}",
          f"({ranged.status_code}, {ranged.headers.get('Content-Range')})")


def check_graph(c, conn) -> None:
    print("\n-- the analysis graph --")
    from mpa_corpus import content, nodes

    kinds = set(nodes.NODE_TYPES)
    types = {t.id for t in content.all_types()}
    n = c.get("/api/admin/pipeline/node-types").json()
    served = {t["kind"] for t in n["node_types"]}
    check("node types served", served == kinds, f"({len(served)})")
    check("content types travel with them",
          {t["id"] for t in n["content_types"]} == types, f"({len(types)})")
    check("a node declares what it reads",
          all("input_type" in t for t in n["node_types"]))
    r = c.get("/api/pipelines/runs")
    runs = r.json() if r.status_code == 200 else {}
    active = int(_scalar(conn, "SELECT value FROM app_settings"
                         " WHERE key = 'active_pipeline_id'"))
    listed = [p["id"] for p in runs.get("pipelines") or []]
    check("the runs page builds, with the active pipeline",
          active in listed, f"({r.status_code}, pipelines {listed})")
    check("the runs payload ships the type registry",
          {t["id"] for t in runs.get("content_types") or []} == types)


def main() -> int:
    _corpus_from_environment()
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.data import connect

    with TestClient(app) as c:
        conn = connect()
        try:
            me = _sign_in(c)
            project = check_projects(c, conn, me)
            check_documents(c, conn, me, project["primary_file_id"])
            hit = check_search(c, conn)
            check_reading(c, hit)
            check_bytes(c, conn, hit["file_id"])
            check_graph(c, conn)
        finally:
            conn.close()
    print(f"\n{ok} ok, {fail} failed, {skipped} skipped")
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
