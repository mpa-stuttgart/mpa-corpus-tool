"""Projects whose files live somewhere else — the host side of a mirror.

`mpa_corpus.mirror` knows how to reflect a listing into the tree and nothing
about where the listing came from. This module is the other half: which
projects are bound to which connected agent, when to ask one for a listing,
and what a change to a mirrored file costs.

**What a change costs** is the part worth reading twice. A file whose bytes
moved starts a new generation, and everything derived from the previous one —
its pages, its figures, its vectors, its metadata — is dropped, because
derived data that outlives the bytes it describes is worse than no derived
data: it answers questions with sentences from a document that no longer says
them. That is the same rule the reconciliation loop follows for uploads
(`mpa_corpus.retention`), and a mirror is not a reason for an exception.

A file that vanished at the holder is removed from the tree with its derived
data. A file whose HOLDER vanished is not touched at all — an agent that is
offline is a file that cannot be read right now, and reading "not reachable" as
"deleted" would let a lost VPN connection empty a corpus.

**What an agent offers is not what a person wants.** An offer says how the
directory it names should enter the corpus: `auto` means the host binds a
project to it by itself, `manual` means it waits to be picked. Both are
decisions somebody wrote in a configuration file on the machine that holds the
files, which is the only place that knows whether a folder is a project or
somebody's desktop.

Auto is a standing instruction and not an event, so it needs the opposite of
itself written down: a project deleted here would be made again on the agent's
next reconnect, five seconds later, forever. `decline` is that opposite — the
one row that says a person has already answered this question. It is cleared
when the same directory is bound by hand, because that is the same person
answering it the other way.
"""
from __future__ import annotations

import logging
import time

from mpa_corpus import mirror, retention, tree
from mpa_corpus.runtime import get_blobs

from backend.services.corpus import channel

_log = logging.getLogger("backend.mirrors")


def bound(conn, instance_id: str) -> list[dict]:
    """The projects a given agent feeds."""
    return [dict(r) for r in conn.execute(
        """SELECT id, name, source_plugin, source_instance, source_path
           FROM projects WHERE source_instance = ?""", (instance_id,))]


def bind(conn, project_id: int, plugin_id: str, instance_id: str,
         path: str) -> None:
    conn.execute(
        """UPDATE projects SET source_plugin = ?, source_instance = ?,
               source_path = ? WHERE id = ?""",
        (plugin_id, instance_id, path, project_id))


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def project_at(conn, plugin_id: str, instance_id: str, path: str) -> int | None:
    """The project bound to exactly this directory of this agent, if there is
    one. The triple is the identity of a binding: `dir` is a kind of holder,
    the laptop and the file server are two of them, and one machine offers
    many directories."""
    row = conn.execute(
        """SELECT id FROM projects WHERE source_plugin = ? AND
               source_instance = ? AND source_path = ?""",
        (plugin_id, instance_id, path)).fetchone()
    return int(row["id"]) if row else None


def decline(conn, plugin_id: str, instance_id: str, path: str) -> None:
    """Remember that this directory is not wanted in the corpus.

    Written when a bound project is deleted. Without it an agent offering
    `create = "auto"` would put the project straight back on its next
    reconnect — which is to say a person could not delete it at all, and the
    only way out would be to edit a file on another machine."""
    conn.execute(
        """INSERT OR IGNORE INTO mirror_declined
               (plugin_id, instance_id, path, declined_at) VALUES (?,?,?,?)""",
        (plugin_id, instance_id, path, _now()))


def undecline(conn, plugin_id: str, instance_id: str, path: str) -> None:
    """The same person, answering the other way: binding a directory by hand
    takes back the refusal, so the mirror behaves as its configuration says
    again."""
    conn.execute(
        """DELETE FROM mirror_declined WHERE plugin_id = ? AND
               instance_id = ? AND path = ?""",
        (plugin_id, instance_id, path))


def declined(conn, plugin_id: str, instance_id: str) -> set[str]:
    return {str(r["path"]) for r in conn.execute(
        "SELECT path FROM mirror_declined WHERE plugin_id = ? AND instance_id = ?",
        (plugin_id, instance_id))}


def _free_name(conn, wanted: str, instance_id: str) -> str:
    """A name that does not already stand for something else.

    Two shares can hold a `probe-01`, and two projects of that name in one list
    are a question nobody can answer from the list. The holder's name is what
    tells them apart, so it is what gets appended — and only when it has to
    be."""
    wanted = (wanted or instance_id).strip() or instance_id
    taken = {str(r["name"]) for r in conn.execute(
        "SELECT name FROM projects")}
    if wanted not in taken:
        return wanted
    candidate = f"{wanted} ({instance_id})"
    suffix = 2
    while candidate in taken:
        candidate = f"{wanted} ({instance_id} {suffix})"
        suffix += 1
    return candidate


def adopt_offers(conn, connection) -> list[int]:
    """Bind a project to every directory this agent says should have one.

    Runs at every connect, and again whenever the agent re-announces what it
    offers — a project folder created on the share this morning is a project
    here this afternoon, without anybody restarting anything.

    Three reasons to skip an offer, and all three are somebody's decision
    rather than a state: it does not ask for a project (`manual`), it already
    has one, or it had one and a person deleted it.

    An offer may also say what a project made from it is analysed FOR
    (`aspects`), and that is a DEFAULT AT CREATION: afterwards the base belongs
    to the project. Otherwise one line of YAML on somebody else's machine would
    silently overwrite what a person chose in the interface here, and every
    reconnect would do it again — the same argument `mirror_declined` is made
    of. A share that really wants the last word says so
    (`aspects_follow_source`), and then it is a stated instruction rather than a
    side effect of re-announcing.

    Which access group the project goes into (`group`, by name) is a default
    at creation too, and has no following at all: afterwards moving a project
    is a decision of the people who administer the groups. An offer that names
    no group, or one the host does not know, makes no project (2026-11-13):
    there is no default group to put it in, a project without one would be
    nobody's, and a line of YAML never makes a group. It is adopted at the
    next announcement that names a known one.
    """
    instance = connection.instance
    plugin_id, instance_id = instance.plugin_id, instance.instance_id
    refused = declined(conn, plugin_id, instance_id)
    created: list[int] = []
    for offer in instance.roots:
        path = str(offer.get("path") or "")
        existing = project_at(conn, plugin_id, instance_id, path)
        if existing is not None:
            _follow_aspects(conn, offer, existing, instance_id, path)
            continue
        if str(offer.get("create") or "manual") != "auto":
            continue
        if path in refused:
            continue
        group_id = _offered_group(conn, offer, instance_id, path)
        if group_id is None:
            continue
        name = _free_name(conn, str(offer.get("label") or path), instance_id)
        # Whether the regular runs pick it up is a default at creation as
        # well, and there is no following it: afterwards a person switches it
        # here. Absent is on, so an agent that never heard of it changes
        # nothing.
        project_id = tree.create_project(
            conn, name, None, aspects=_offered_aspects(offer),
            analysis_enabled=offer.get("analysis_enabled") is not False)
        conn.execute("UPDATE projects SET group_id = ? WHERE id = ?",
                     (group_id, project_id))
        bind(conn, project_id, plugin_id, instance_id, path)
        created.append(project_id)
        _log.info("mirror: %s offers %s — project %s (%s)", instance_id, path,
                  project_id, name)
    if created:
        conn.commit()
    return created


def _offered_group(conn, offer: dict, instance_id: str, path: str) -> int | None:
    """The access group an offer names; None — and a warning — when it names
    none or one that does not exist: then no project is made."""
    from backend.data import access

    wanted = str(offer.get("group") or "").strip()
    found = access.group_by_name(conn, wanted) if wanted else None
    if found is None:
        if wanted:
            _log.warning("mirror: %s offers %s for group %r, which does not"
                         " exist — no project made", instance_id, path, wanted)
        else:
            _log.warning("mirror: %s offers %s with create = auto but no"
                         " group — no project made", instance_id, path)
    return found


def _offered_aspects(offer: dict) -> list[str] | None:
    """The base set an offer names, None where it names none.

    The distinction is the whole reason this is not a list comprehension at the
    call site: an ABSENT key is "this share has no opinion" and leaves the
    project's base unset, while an empty list is "analysed for nothing at all".
    An agent from before aspects existed sends no key, and must not thereby
    silence every project it offers.
    """
    raw = offer.get("aspects")
    if raw is None:
        return None
    return [str(a).strip() for a in raw if str(a).strip()]


def _follow_aspects(conn, offer: dict, project_id: int, instance_id: str,
                    path: str) -> None:
    """Re-seat an existing project's base, but only where the share said it
    keeps deciding.

    The one place `adopt_offers` touches a project it did not just make, and it
    is gated on a field somebody had to write on purpose. Silence here is the
    default and it means the person at the interface wins.
    """
    if not offer.get("aspects_follow_source"):
        return
    wanted = _offered_aspects(offer)
    if wanted is None:
        return
    import json
    row = conn.execute("SELECT aspects FROM projects WHERE id = ?",
                       (int(project_id),)).fetchone()
    current = (row["aspects"] if row else None) or ""
    if json.dumps(sorted(set(wanted)), ensure_ascii=False) == current:
        return
    touched = tree.set_project_aspects(conn, int(project_id), wanted)
    conn.commit()
    _log.info("mirror: %s says %s is analysed for %s — %d files re-resolved",
              instance_id, path, ",".join(sorted(set(wanted))) or "nothing",
              touched)


def ref_prefix(conn, project_id: int, instance_id: str) -> str:
    """What every key of this project at this holder begins with.

    The key a holder is asked with is the WHOLE way to the file: the instance,
    then the directory the project is bound to, then the path inside it. The
    agent that answers keeps no memory of bindings — it resolves a path under
    its own root — so everything it needs has to be in the key, and two
    projects bound to two directories of one agent cannot produce the same one.

    One function rather than two spellings of the same string: a listing writes
    these keys and an upload writes one beside them, and a mirror where the two
    disagree stores a file the next listing cannot recognise as the one it just
    saw.
    """
    row = conn.execute("SELECT source_path FROM projects WHERE id = ?",
                       (project_id,)).fetchone()
    bound = (row["source_path"] if row else "") or ""
    return f"{instance_id}/{bound}".rstrip("/") if bound else instance_id


def holder_of(conn, project_id: int) -> tuple[str, str] | None:
    """(plugin, instance) this project is bound to, or None if it lives here."""
    row = conn.execute(
        "SELECT source_plugin, source_instance FROM projects WHERE id = ?",
        (project_id,)).fetchone()
    if not row or not row["source_instance"]:
        return None
    return str(row["source_plugin"] or ""), str(row["source_instance"])


def is_holder(plugin_id: str) -> bool:
    """Whether this plugin holds files for a BINDING rather than for the corpus.

    A plugin the deployment gave no address to is one that dials IN, and it
    dials in per instance: its keys begin with an instance id, so its files
    are reachable through a project's binding and through nothing else.

    Asked of the deployment's inventory and not of the moment. An agent that
    is offline is still the kind of plugin whose keys begin with an instance,
    and a placement that fell back on the corpus's own store while a laptop
    was shut would put half of a share's uploads somewhere the share will
    never show them.
    """
    from backend.services.corpus import plugins as registry

    return plugin_id not in registry.addresses()


def apply(conn, project_id: int, plugin_id: str, instance_id: str,
          entries: list[dict], final: bool = True,
          listed: set[str] | None = None) -> dict:
    """One message of a listing (or one change) into the tree, with what it
    costs paid. `listed` carries what the earlier messages of the same listing
    named (`mirror.apply_inventory`).

    Returns a small report — what the caller logs and the tests assert on."""
    rows = [mirror.Entry(path=str(e.get("path") or ""),
                         size=_size(e.get("size")),
                         revision=str(e.get("revision") or ""),
                         content_type=str(e.get("content_type")
                                          or "application/octet-stream"),
                         aspects=_entry_aspects(e))
            for e in entries or ()]
    _warn_unknown_aspects(conn, plugin_id, instance_id, rows)
    result = mirror.apply_inventory(
        conn, project_id, storage_plugin=plugin_id,
        ref_prefix=ref_prefix(conn, project_id, instance_id),
        entries=rows, final=final, listed=listed)

    stale: list[str] = []
    for file_id in result.changed:
        # New bytes: what the old ones produced is gone. `drop_narrow` empties
        # the pages and the figures of the previous generation; the generic
        # projection follows the version.
        stale.extend(retention.derived_blobs(conn, file_id))
        retention.drop_narrow(conn, file_id)
    for file_id in result.removed:
        stale.extend(retention.purge(conn, file_id))
        tree.remove(conn, file_id)
    conn.commit()

    if stale:
        blobs = get_blobs()
        for key in stale:
            try:
                blobs.delete(key)
            except Exception:      # noqa: BLE001 -- a blob already gone is fine
                pass
    report = {"added": len(result.added), "changed": len(result.changed),
              "removed": len(result.removed), "unchanged": result.unchanged,
              "rescoped": len(result.rescoped), "refused": len(result.refused)}
    if result.touched():
        _log.info("mirror %s/%s -> project %s: %s", plugin_id, instance_id,
                  project_id, report)
    if result.refused:
        # Every one of them, by name, once per message: an entry left out is a
        # file nobody will find, and the reason is the only clue to why.
        _log.warning("mirror %s/%s -> project %s: %d entries refused: %s",
                     plugin_id, instance_id, project_id, len(result.refused),
                     "; ".join(f"{path} ({why})"
                               for path, why in result.refused[:REFUSED_NAMED]))
    return report


def _entry_aspects(entry: dict) -> tuple[str, ...] | None:
    """The scope a rule of the agent's source set for this file, None where
    none did. Absent and empty are two answers, as for an offer: absent takes
    the project's base, `[]` is analysed for nothing."""
    raw = entry.get("aspects")
    if raw is None or not isinstance(raw, (list, tuple)):
        return None
    return tuple(sorted({str(a).strip() for a in raw if str(a).strip()}))


def known_aspects(conn) -> frozenset[str]:
    """Every aspect name this platform can do something with: what any node
    of any pipeline declares, every level of the installation and of every
    group, and `*`."""
    import json
    from mpa_corpus import aspects as aspect_gates
    from mpa_corpus import graph as pipelines
    nodes = []
    for row in conn.execute("SELECT DISTINCT kind, aspects FROM pipeline_nodes"):
        raw = row["aspects"]
        try:
            raw = json.loads(raw) if raw else None
        except (ValueError, TypeError):
            raw = None
        nodes.append({"kind": row["kind"], "aspects": raw})
    names = set(aspect_gates.catalog(nodes)) | {aspect_gates.ALL}
    domains = {None} | {r[0] for r in conn.execute(
        "SELECT DISTINCT domain FROM pipelines")}
    for domain in domains:
        names |= {level["id"] for level in aspect_gates.configured_levels(
            conn, pipelines.SEED_LEVELS, domain)}
    return frozenset(names)


def _warn_unknown_aspects(conn, plugin_id: str, instance_id: str,
                          rows: list) -> None:
    """Say which names a source's rules use that nothing here knows.

    Such a name opens no gate — it is a name like any other that no step
    declares — so a typo in a rule analyses a file for LESS than meant, never
    for more. But nothing would say so, and the person at the share is the one
    who has to fix it: one line per message, with the names and how many files
    carry them."""
    named = [a for r in rows if r.aspects for a in r.aspects]
    if not named:
        return
    unknown = sorted(set(named) - known_aspects(conn))
    if not unknown:
        return
    files = sum(1 for r in rows if r.aspects and set(r.aspects) & set(unknown))
    _log.warning("mirror %s/%s: %d files name aspects nothing here knows: %s"
                 " — they open nothing", plugin_id, instance_id, files,
                 ", ".join(unknown))


#: How many refused entries one warning names; the count says the rest.
REFUSED_NAMED = 20

#: The largest size a row holds (`files.file_size` is a signed 64-bit integer).
_SIZE_MAX = 2**63 - 1


def _size(value) -> int | None:
    """A size as the agent said it, or None for one no column can hold: a
    negative, a fraction, a string, a number past 64 bits. Unknown is what the
    row says then — the size is a fact about the bytes, and the bytes are
    still there to be read."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value <= _SIZE_MAX else None


def apply_removed(conn, project_id: int, paths: list[str]) -> dict:
    """What the watcher saw disappear.

    Deletion by NAME rather than by a listing: the watcher knows one path went
    away and knows nothing about the rest of the tree, so this may never fall
    back on "everything I was not told about is gone". A path that is not in
    the project is not an error — a watcher reports what it sees, including
    files this corpus never mirrored."""
    removed, stale = [], []
    for path in paths:
        row = conn.execute(
            "SELECT id, content_type FROM files WHERE project_id = ?"
            " AND path_in_project = ?", (project_id, path)).fetchone()
        if row is None:
            continue
        if row["content_type"] == tree.FOLDER:
            # A folder goes when the last thing in it does; removing it here
            # would fail on the children the watcher is about to report.
            continue
        stale.extend(retention.purge(conn, int(row["id"])))
        tree.remove(conn, int(row["id"]))
        removed.append(int(row["id"]))
    conn.commit()
    if stale:
        blobs = get_blobs()
        for key in stale:
            try:
                blobs.delete(key)
            except Exception:      # noqa: BLE001
                pass
    return {"added": 0, "changed": 0, "removed": len(removed), "unchanged": 0}


def ask_for_listing(connection, conn, only: list[int] | None = None) -> None:
    """Ask a connected agent for everything it holds for us.

    The one-way sync at connect time, and the reason a mirror survives being
    away: while the agent was gone the directory kept changing, and no watcher
    was there to see it. The listing is the truth; the events that follow are
    the increments.

    `only` narrows it to projects just bound. A container that gained one
    folder has not changed the other five hundred, and listing them all
    because one appeared would make a busy share unusable."""
    wanted = set(only) if only is not None else None
    for project in bound(conn, connection.instance.instance_id):
        if wanted is not None and int(project["id"]) not in wanted:
            continue
        try:
            # The answer comes after the whole listing, and a walk of a big
            # share on a slow disk is minutes. Timed out at the minute, the
            # next project's walk started beside it and the two shared the disk.
            connection.call("sync", {"project_id": project["id"],
                                     "path": project["source_path"] or ""},
                            timeout=channel.READ_TIMEOUT)
        except Exception as exc:      # noqa: BLE001
            _log.warning("mirror: %s could not list %s — %s",
                         connection.instance.instance_id, project["name"], exc)
