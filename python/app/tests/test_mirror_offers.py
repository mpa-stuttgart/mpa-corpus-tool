"""What an agent offers, and what the corpus does about it.

An agent says of every directory it mirrors whether it should be a project by
itself (`create = "auto"`) or wait to be picked (`manual`). That is a standing
instruction and not an event: it is re-announced at every connect, and again
whenever a folder appears on the share. So the two things worth guarding are
that the instruction is carried out once rather than every five seconds, and
that a person can say no to it — a project deleted here would otherwise be made
again by the next reconnect, forever.
"""
from __future__ import annotations

from tests.support_groups import first_group

import pytest

from backend.services.corpus import channel, mirrors


@pytest.fixture(autouse=True)
def _clean():
    yield
    channel.reset()


@pytest.fixture(autouse=True)
def _group(db):
    """The group the offers here name: an offer without a group the host
    knows makes no project (no default group since 2026-11-13; that case is
    `test_every_project_names_its_group.py`)."""
    conn = db.connect()
    try:
        first_group(conn)
    finally:
        conn.close()


class _Agent:
    """A connected agent without a socket under it: what it offers, and
    nothing else. `adopt_offers` reads exactly that."""

    def __init__(self, instance_id="laptop-7", plugin_id="dir", roots=()):
        self.instance = channel.Instance(
            plugin_id=plugin_id, instance_id=instance_id, roots=tuple(roots))
        self.calls: list[tuple[str, dict]] = []

    def call(self, op, args=None, timeout=None):
        self.calls.append((op, dict(args or {})))
        return {}


def _offer(path, create="auto", label=None, write=(), **extra):
    """`extra` is for the keys an offer may or may not carry — `aspects` is
    absent unless a share said something, and absent is a different instruction
    from empty."""
    return {"path": path, "label": label or path.split("/")[-1],
            "create": create, "write": list(write), "group": "Allgemein",
            **extra}


def _projects(conn):
    return {str(r["name"]): str(r["source_path"] or "") for r in conn.execute(
        "SELECT name, source_path FROM projects")}


def test_a_directory_that_asks_for_a_project_gets_one(db):
    agent = _Agent(roots=[_offer("vorhaben/probe-01"),
                          _offer("vorhaben/probe-02")])
    conn = db.connect()
    try:
        created = mirrors.adopt_offers(conn, agent)
        assert len(created) == 2
        assert _projects(conn) == {"probe-01": "vorhaben/probe-01",
                                   "probe-02": "vorhaben/probe-02"}
    finally:
        conn.close()


def test_an_offer_that_waits_to_be_picked_is_not_taken(db):
    """`manual` is the whole of a person's decision being asked for. It still
    appears in the list of what can be bound — that is `/api/project-sources` —
    and nothing here creates it."""
    agent = _Agent(roots=[_offer("archiv", create="manual")])
    conn = db.connect()
    try:
        assert mirrors.adopt_offers(conn, agent) == []
        assert _projects(conn) == {}
    finally:
        conn.close()


def test_a_second_connect_does_not_make_a_second_project(db):
    """The offer is re-announced at every connect, and a laptop reconnects
    every time a lid closes. Twice is once."""
    agent = _Agent(roots=[_offer("vorhaben/probe-01")])
    conn = db.connect()
    try:
        mirrors.adopt_offers(conn, agent)
        assert mirrors.adopt_offers(conn, agent) == []
        assert len(_projects(conn)) == 1
    finally:
        conn.close()


def test_a_folder_that_appears_later_is_adopted_then(db):
    """A container is read at the moment it is asked, so a project folder made
    on the share this morning is a project here this afternoon — the agent
    re-announces, and only the new one is created."""
    agent = _Agent(roots=[_offer("vorhaben/probe-01")])
    conn = db.connect()
    try:
        mirrors.adopt_offers(conn, agent)
        agent.instance.roots = (_offer("vorhaben/probe-01"),
                                _offer("vorhaben/probe-02"))
        created = mirrors.adopt_offers(conn, agent)
        assert len(created) == 1
        assert set(_projects(conn)) == {"probe-01", "probe-02"}
    finally:
        conn.close()


def test_a_deleted_project_is_not_made_again(db):
    """The reason `mirror_declined` exists. Without it a person could not
    delete an auto-created project at all: it would be back five seconds
    later, and the only way out would be editing a file on another machine."""
    agent = _Agent(roots=[_offer("vorhaben/probe-01")])
    conn = db.connect()
    try:
        [project_id] = mirrors.adopt_offers(conn, agent)
        # What the delete route does, without the rest of the delete.
        mirrors.decline(conn, "dir", "laptop-7", "vorhaben/probe-01")
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        conn.commit()

        assert mirrors.adopt_offers(conn, agent) == []
        assert _projects(conn) == {}
    finally:
        conn.close()


def test_binding_it_by_hand_takes_the_refusal_back(db):
    """The same person answering the other way. After that the agent's
    configuration means what it says here again — a directory deleted once is
    not a directory refused forever."""
    agent = _Agent(roots=[_offer("vorhaben/probe-01")])
    conn = db.connect()
    try:
        mirrors.decline(conn, "dir", "laptop-7", "vorhaben/probe-01")
        conn.commit()
        assert mirrors.adopt_offers(conn, agent) == []

        mirrors.undecline(conn, "dir", "laptop-7", "vorhaben/probe-01")
        conn.commit()
        assert len(mirrors.adopt_offers(conn, agent)) == 1
    finally:
        conn.close()


def test_a_refusal_belongs_to_one_directory_of_one_machine(db):
    """Two machines can mirror a share of the same shape, and one folder on one
    of them being unwanted says nothing about the other."""
    laptop = _Agent("laptop-7", roots=[_offer("vorhaben/probe-01")])
    server = _Agent("fileserver", roots=[_offer("vorhaben/probe-01")])
    conn = db.connect()
    try:
        mirrors.decline(conn, "dir", "laptop-7", "vorhaben/probe-01")
        conn.commit()
        assert mirrors.adopt_offers(conn, laptop) == []
        assert len(mirrors.adopt_offers(conn, server)) == 1
    finally:
        conn.close()


def test_two_shares_with_the_same_folder_name_are_two_readable_projects(db):
    """A list with two rows called `probe-01` is a question nobody can answer
    from the list, so the holder's name is what tells them apart — and only
    where it has to."""
    laptop = _Agent("laptop-7", roots=[_offer("vorhaben/probe-01")])
    server = _Agent("fileserver", roots=[_offer("archiv/probe-01")])
    conn = db.connect()
    try:
        mirrors.adopt_offers(conn, laptop)
        mirrors.adopt_offers(conn, server)
        assert set(_projects(conn)) == {"probe-01", "probe-01 (fileserver)"}
    finally:
        conn.close()


def test_only_the_new_projects_are_listed_again(db):
    """A container that gained one folder has not changed the other five
    hundred, and asking for all of them because one appeared makes a busy
    share unusable."""
    agent = _Agent(roots=[_offer("vorhaben/probe-01")])
    conn = db.connect()
    try:
        mirrors.adopt_offers(conn, agent)
        agent.instance.roots = (_offer("vorhaben/probe-01"),
                                _offer("vorhaben/probe-02"))
        created = mirrors.adopt_offers(conn, agent)
        mirrors.ask_for_listing(agent, conn, only=created)

        assert [args["path"] for op, args in agent.calls if op == "sync"] \
            == ["vorhaben/probe-02"]
    finally:
        conn.close()


# --- what a share says a project is analysed FOR -------------------------------

def _base(conn, name):
    row = conn.execute("SELECT aspects FROM projects WHERE name = ?",
                       (name,)).fetchone()
    return row["aspects"] if row else "missing"


def test_a_share_can_say_what_its_projects_are_for(db):
    """A project created with no base analyses only what no aspect gates, which
    for the seeded graph is close to nothing. The share is the only place the
    platform can ask at the moment it creates one."""
    agent = _Agent(roots=[_offer("vorhaben/probe-01",
                                 aspects=["text", "metadata"])])
    conn = db.connect()
    try:
        mirrors.adopt_offers(conn, agent)
        assert _base(conn, "probe-01") == '["metadata", "text"]'
    finally:
        conn.close()


def test_saying_nothing_is_not_saying_nothing_at_all(db):
    """An agent from before aspects existed sends no key, and must not thereby
    silence every project it offers. NULL is "nobody chose"; `[]` would be
    "analysed for nothing", and the two are answered differently everywhere."""
    agent = _Agent(roots=[_offer("vorhaben/probe-01")])
    conn = db.connect()
    try:
        mirrors.adopt_offers(conn, agent)
        assert _base(conn, "probe-01") is None
    finally:
        conn.close()


def test_the_share_seeds_the_base_and_then_lets_go(db):
    """The question `mirror_declined` already answers for existence, asked of
    the base: a person changes it here, the agent reconnects and re-announces
    what it always announces, and the person's answer stands. Otherwise one line
    of YAML on somebody else's machine would win every five seconds."""
    from mpa_corpus import tree

    agent = _Agent(roots=[_offer("vorhaben/probe-01", aspects=["text"])])
    conn = db.connect()
    try:
        created = mirrors.adopt_offers(conn, agent)
        tree.set_project_aspects(conn, created[0], ["figures"])
        conn.commit()
        mirrors.adopt_offers(conn, agent)          # the same offer, again
        assert _base(conn, "probe-01") == '["figures"]'
    finally:
        conn.close()


def test_a_share_that_says_it_keeps_deciding_does(db):
    """Not the default, and it has to be written on purpose — but then it is a
    stated instruction rather than a side effect of re-announcing."""
    from mpa_corpus import tree

    agent = _Agent(roots=[_offer("vorhaben/probe-01", aspects=["text"],
                                 aspects_follow_source=True)])
    conn = db.connect()
    try:
        created = mirrors.adopt_offers(conn, agent)
        tree.set_project_aspects(conn, created[0], ["figures"])
        conn.commit()
        mirrors.adopt_offers(conn, agent)
        assert _base(conn, "probe-01") == '["text"]'
    finally:
        conn.close()


def _analysis(conn, name):
    return conn.execute("SELECT analysis_enabled FROM projects WHERE name = ?",
                        (name,)).fetchone()[0]


def test_a_share_can_create_its_projects_switched_off(db):
    agent = _Agent(roots=[_offer("vorhaben/probe-01", analysis_enabled=False),
                          _offer("vorhaben/probe-02")])
    conn = db.connect()
    try:
        mirrors.adopt_offers(conn, agent)
        assert _analysis(conn, "probe-01") == 0
        # Saying nothing is on, which is what an older agent says.
        assert _analysis(conn, "probe-02") == 1
    finally:
        conn.close()


def test_switching_analysis_on_here_outlives_the_next_connect(db):
    """A default at creation, with no following: the person's switch stands."""
    from mpa_corpus import tree

    agent = _Agent(roots=[_offer("vorhaben/probe-01", analysis_enabled=False)])
    conn = db.connect()
    try:
        [project_id] = mirrors.adopt_offers(conn, agent)
        tree.set_project_analysis(conn, project_id, True)
        conn.commit()
        mirrors.adopt_offers(conn, agent)
        assert _analysis(conn, "probe-01") == 1
    finally:
        conn.close()


def test_following_the_share_creates_no_second_project(db):
    """The one place `adopt_offers` touches a project it did not just make. It
    must still not make another one."""
    agent = _Agent(roots=[_offer("vorhaben/probe-01", aspects=["text"],
                                 aspects_follow_source=True)])
    conn = db.connect()
    try:
        mirrors.adopt_offers(conn, agent)
        assert mirrors.adopt_offers(conn, agent) == []
        assert len(_projects(conn)) == 1
    finally:
        conn.close()
