"""A file changes on the share. Does the product notice, and what does it cost?

The unit suite proves each rule of `mpa_corpus.reconcile` in isolation. This
walks the whole thing against a corpus the real ingest built: it replaces a
report's bytes the way a colleague would (same name, same place, different
content), runs the real sweep, and then asks the product the questions a person
would ask afterwards — does the search stop answering from the old text, does
the viewer serve the new file, and does an answer that cited the old one say
so.

    export MPA_SQLITE_PATH=<copy>/mpa.db MPA_BLOB_DIR=<copy>/blobs
    uv run python tools/fabricate_corpus.py --projects 6 --pages 4
    uv run python python/app/tests/e2e/reconciliation.py

Not part of `pytest` on purpose: it wants a corpus that already exists, and it
DELETES derived data and REPLACES a report's bytes — which is the whole point,
and not something a hermetic suite should be doing to a developer's database by
accident. Run it on a copy of a fabricated corpus; it refuses the repository's
own `data/`. Every expected count is read from the corpus itself.
"""
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
CREDS = {"username": "admin", "password": "hunter2hunter2"}
PDF = "application/pdf"
FOLDER = "inode/directory"
REPLACED_PAGES = [
    "Berichtigte Fassung: Zugversuch an Probe C",
    "Kerbschlagarbeit 63 J bei Raumtemperatur",
    "Nachtrag zur Waermebehandlung",
]
REPLACED_WORDS = {w.lower() for page in REPLACED_PAGES for w in page.split()}

ok = fail = 0


def check(label, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  ok    {label} {extra}")
    else:
        fail += 1
        print(f"  FAIL  {label} {extra}")


def _corpus_from_environment() -> None:
    """Refuse to guess the corpus, and refuse the repository's own one: this
    replaces bytes and drops derived data. The workers stay off — the sweep is
    run here, by hand, once per question."""
    missing = [k for k in ("MPA_SQLITE_PATH", "MPA_BLOB_DIR")
               if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"set {' and '.join(missing)} to a copy of a"
                         " fabricated corpus (see the module docstring)")
    index = Path(os.environ["MPA_SQLITE_PATH"]).resolve()
    if index.is_relative_to(REPO / "data"):
        raise SystemExit(f"refusing to replace files in {index} — point"
                         " MPA_SQLITE_PATH at a copy of a fabricated corpus")
    for flag in ("MPA_ANALYSIS_WORKER", "MPA_EVAL_WORKER"):
        os.environ[flag] = "0"
    sys.path.insert(0, str(REPO / "python" / "app"))


def _scalar(conn, sql, *params):
    return conn.execute(sql, params).fetchone()[0]


def replacement(pages):
    """A report of these pages, one line of text each (reportlab, the PDF
    plugin's fixture library)."""
    import io

    from reportlab.pdfgen import canvas
    out = io.BytesIO()
    cv = canvas.Canvas(out, pagesize=(595, 842))
    for text in pages:
        cv.setFont("Helvetica", 11)
        cv.drawString(72, 842 - 720, text)
        cv.showPage()
    cv.save()
    return out.getvalue()


def _sign_in(c) -> dict:
    if c.post("/api/auth/register", json=CREDS).status_code != 200:
        assert c.post("/api/auth/login", json=CREDS).status_code == 200, \
            "cannot sign in"
    return c.get("/api/auth/me").json()


def _file_under_test(c, conn) -> dict:
    """The primary report of the first listed project that has one, with what
    the corpus knows about it before anything moves."""
    projects = c.get("/api/projects").json()["projects"]
    file_id = next(p["primary_file_id"] for p in projects
                   if p["primary_file_id"] is not None
                   and _scalar(conn, "SELECT content_type FROM files"
                               " WHERE id = ?", p["primary_file_id"]) == PDF)
    row = dict(conn.execute(
        "SELECT id, name, filename, storage_plugin, storage_ref,"
        " content_version FROM files WHERE id = ?", (file_id,)).fetchone())
    row["old_text"] = " ".join(r[0] for r in conn.execute(
        "SELECT text FROM item_text WHERE file_id = ? AND text != ''"
        " ORDER BY ordinal", (file_id,)))
    row["old_pages"] = _scalar(conn, "SELECT COUNT(*) FROM items"
                               " WHERE file_id = ?", file_id)
    row["generation"] = int(row["content_version"])
    print(f"\n-- the file under test: {row['name']} --")
    check("it has a generation", row["generation"] >= 1,
          f"(generation {row['generation']})")
    check("its pages are indexed", row["old_pages"] > 0 and row["old_text"],
          f"({row['old_pages']} pages)")
    return row


def _stored(conn) -> int:
    """What a sweep examines: every file somebody stores (`reconcile.due`)."""
    return _scalar(conn, "SELECT COUNT(*) FROM files WHERE content_type <> ?"
                   " AND storage_plugin IS NOT NULL AND storage_ref IS NOT NULL",
                   FOLDER)


def check_first_sight(conn, f) -> None:
    from mpa_corpus import reconcile

    print("\n-- first sight records, it does not adopt --")
    stored = _stored(conn)
    report = reconcile.sweep(conn, limit=stored + 10)
    check("every file was examined",
          report["checked"].get("recorded", 0) == stored,
          f"({stored} stored, {report['checked']})")
    check("nothing was adopted", report["checked"].get("changed", 0) == 0)
    after = conn.execute("SELECT content_version, content_revision FROM files"
                         " WHERE id = ?", (f["id"],)).fetchone()
    check("the generation did not move",
          after["content_version"] == f["generation"])
    check("but the revision is now on record", bool(after["content_revision"]),
          (after["content_revision"] or "")[:12] + "…")
    check("the pages are untouched",
          _scalar(conn, "SELECT COUNT(*) FROM items WHERE file_id = ?",
                  f["id"]) == f["old_pages"])

    print("\n-- a second sweep over unchanged bytes --")
    report = reconcile.sweep(conn, limit=stored + 10)
    check("everything reads as unchanged",
          report["checked"].get("unchanged", 0) == stored,
          str(report["checked"]))


def replace_on_share(conn, f) -> bytes:
    """Somebody saves a corrected report over the old one, and the sweep
    notices. A derived attribute of the old generation is planted first, to
    watch it go."""
    from mpa_corpus import reconcile, storage

    print("\n-- somebody replaces the report on the share --")
    data = replacement(REPLACED_PAGES)
    storage.get(f["storage_plugin"]).put(f["storage_ref"], data)
    conn.execute("INSERT OR REPLACE INTO file_attributes (file_id, step_key,"
                 " key, value, ordinal) VALUES (?, 'e2e', 'summary', 'alt', 0)",
                 (f["id"],))
    conn.commit()
    report = reconcile.sweep(conn, limit=_stored(conn) + 10)
    check("exactly one file was adopted", report["checked"].get("changed") == 1,
          str(report["checked"]))
    return data


def check_adoption(conn, f) -> None:
    file_id, generation = f["id"], f["generation"]
    row = conn.execute("SELECT content_version, content_changed_at"
                       " FROM files WHERE id = ?", (file_id,)).fetchone()
    check("the next generation has begun",
          row["content_version"] == generation + 1,
          f"({generation} -> {row['content_version']})")
    check("and it is dated", bool(row["content_changed_at"]),
          row["content_changed_at"])
    check("the derived attributes of the previous generation are gone",
          _scalar(conn, "SELECT COUNT(*) FROM file_attributes"
                  " WHERE file_id = ?", file_id) == 0)
    # But the PARTS stay: they carry the generation they belong to, and the
    # retention sweep retires them when a successor stands on its own. They
    # stay readable at their address, which a citation pinned to them needs;
    # the search answers from the current generation only (check_answers).
    check("the previous generation is still readable",
          _scalar(conn, "SELECT COUNT(*) FROM items WHERE file_id = ?"
                  " AND file_version = ?", file_id, generation)
          == f["old_pages"])


def check_answers(c, f, data) -> None:
    print("\n-- what the product answers now --")
    file_id = f["id"]
    # Not a word of the replacement, and not one of the file's name: a name
    # matches the file, not a page of either generation.
    word = next((w.strip(",.;:()") for w in f["old_text"].split()
                 if len(w.strip(",.;:()")) > 7
                 and w.strip(",.;:()").lower() not in REPLACED_WORDS
                 and w.strip(",.;:()").lower() not in f["name"].lower()), None)
    check("a word of the old text could be picked", word is not None,
          f"({word!r})")
    if word:
        stale = c.get("/api/search", params={"q": word, "limit": 50}).json()
        found = [h for h in stale.get("hits") or []
                 if h.get("file_id") == file_id]
        # The search answers from the current generation only
        # (`shared.scope_sql`): the old text reads exactly like a report, and
        # a hit in it would cite bytes the share no longer holds. Until the
        # new bytes are divided, the file has no hits at all.
        check("the old text is no longer found",
              not found, f"({len(found)} hits for {word!r})")
    served = c.get(f"/api/content/{file_id}")
    check("the viewer serves the new bytes",
          served.status_code == 200 and served.content == data,
          f"({served.status_code}, {len(served.content)} bytes)")
    pinned = c.get(f"/api/content/{file_id}",
                   params={"version": f["generation"]})
    check(f"a request pinned to generation {f['generation']} is refused,"
          " not silently answered", pinned.status_code == 409,
          f"({pinned.status_code})")


def _cited(c, chat_id) -> list[dict]:
    loaded = c.get(f"/api/chats/{chat_id}").json()
    return [n for n in loaded["nodes"] if n["role"] == "agent"][0]["sources"]


def check_citations(c, conn, me, f) -> None:
    """A citation by name and page is dated against the message; one that
    carries its file and generation is judged by the generation alone."""
    from backend.services import chat_history

    print("\n-- a citation written before the change --")
    # Made through the service, not the route: POST /api/chats schedules an
    # LLM-generated title as a background task, and this walk runs without a
    # model. What is being tested is the READ path, and that goes over HTTP.
    chat = chat_history.create_chat(me["id"], "Kerbschlagarbeit?", lang="de",
                                    group_id=me.get("group"))
    chat_history.add_nodes(me["id"], chat["id"], [
        {"id": "m1", "parent_id": None, "role": "user", "content": "Frage"},
        {"id": "m2", "parent_id": "m1", "role": "agent",
         "content": "[Quelle 1] [Quelle 2]",
         "sources": [{"no": 1, "file": f["filename"], "page": 1},
                     {"no": 2, "file": f["filename"], "file_id": f["id"],
                      "file_version": f["generation"], "page": 1}]},
    ])
    by_name, by_generation = _cited(c, chat["id"])
    check("a citation by name, written after the change, is NOT dead",
          not by_name.get("dead"))
    check("a citation of the previous generation is dead",
          by_generation.get("dead") is True)

    conn.execute("UPDATE files SET content_changed_at = '2099-01-01T00:00:00Z'"
                 " WHERE id = ?", (f["id"],))
    conn.commit()
    by_name, _ = _cited(c, chat["id"])
    check("a citation by name that the file outlived is marked dead",
          by_name.get("dead") is True)


def main() -> int:
    _corpus_from_environment()
    from fastapi.testclient import TestClient

    from backend.api import app
    from backend.data import connect

    with TestClient(app) as c:
        me = _sign_in(c)
        conn = connect()
        try:
            f = _file_under_test(c, conn)
            check_first_sight(conn, f)
            data = replace_on_share(conn, f)
            check_adoption(conn, f)
            check_answers(c, f, data)
            check_citations(c, conn, me, f)
        finally:
            conn.close()
    print(f"\n{ok} ok, {fail} failed")
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
