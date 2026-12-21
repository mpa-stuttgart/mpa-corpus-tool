"""A group analyses with the standard pipeline until it makes its own.

2026-10-15: "the groups should be able to modify the analysis pipelines, as
their content might differ drastically" — and every group got a copy of the
default group's pipeline the moment it was made. Since 2026-11-13 there is no
default group: the standard pipeline is the installation's (domain None). 2026-10-25: a group does not
need to define a pipeline at all. Until its admins ask for one of its own it
INHERITS the default pipeline (`access.inherits`): its projects are in the
default domain's scope, computed and read with the default pipeline's adopted
run, and an edit to the default pipeline reaches it.

`start` is the asking: a copy of the default pipeline in the group's own
domain, started and adopted, without recomputing anything the two share (one
fingerprint, one step key). `inherit` goes back: the group's pipelines and
runs go, and its projects fall back into the default domain on the next query.
"""
from __future__ import annotations

import logging

from mpa_corpus import aspects as aspect_gates
from mpa_corpus import graph as pipelines

from backend.data import access

_log = logging.getLogger("backend.group_analysis")


def start(conn, group_id: int, group_name: str) -> dict | None:
    """Give a group a pipeline of its own: a copy of the standard primary
    pipeline, started and adopted, and the installation's levels — at once,
    and without recomputing anything the two share. Its admins change it from
    there. None: the group already has a pipeline, or there is none to
    copy."""
    domain = access.own_domain_of_group(conn, group_id)
    if domain is None or conn.execute(
            "SELECT 1 FROM pipelines WHERE domain = ?", (domain,)).fetchone():
        return None
    base_id = pipelines.primary_id(conn)
    if base_id is None:
        return None
    base = conn.execute("SELECT name FROM pipelines WHERE id = ?",
                        (base_id,)).fetchone()
    name, n = f"{base['name']} – {group_name}", 2
    while conn.execute("SELECT 1 FROM pipelines WHERE name = ?",
                       (name,)).fetchone() is not None:
        name, n = f"{base['name']} – {group_name} ({n})", n + 1
    made = pipelines.copy_into(conn, base_id, domain, name)
    if aspect_gates.levels_customized(conn):
        aspect_gates.store_levels(conn, aspect_gates.configured_levels(
            conn, pipelines.SEED_LEVELS), domain)
        conn.commit()
    return made


def inherit(conn, group_id: int) -> int:
    """Take a group back to the default pipeline: its own pipelines go, with
    their runs and its data state (`graph.delete_domain`); what they computed
    is left to the cleanup like anything nothing references. Returns how many
    pipelines went; 0 for one that already inherits."""
    domain = access.own_domain_of_group(conn, group_id)
    if domain is None:
        return 0
    return pipelines.delete_domain(conn, domain)


__all__ = ["inherit", "start"]
