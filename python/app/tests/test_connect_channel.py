"""The channel an agent dials in on — routing, refusals, and what a drop costs.

A plugin this deployment runs is an address the host calls. An agent that
mirrors a directory on somebody's workstation cannot be called, so it calls,
and the host asks its questions down the socket it opened. These tests hold the
parts of that inversion that could quietly go wrong.
"""
from __future__ import annotations

import pytest

from backend.services.corpus import channel


@pytest.fixture(autouse=True)
def _clean():
    yield
    channel.reset()


class FakeSocket:
    def __init__(self):
        self.sent = []

    async def send_text(self, text):
        self.sent.append(text)


def _connection(instance_id="labor", plugin_id="dir", uploads=False,
                roots=()):
    instance = channel.Instance(plugin_id=plugin_id, instance_id=instance_id,
                                uploads=uploads, roots=tuple(roots))
    return channel.Connection(FakeSocket(), loop=None, instance=instance)


#: What an agent offers: a read-only shelf and one working folder, which is the
#: case the permissions exist for — one machine, two directories, two answers.
ROOTS = (
    {"path": "berichte", "label": "Berichte", "create": "auto",
     "write": ["upload", "delete"]},
    {"path": "archiv", "label": "Archiv", "create": "manual", "write": []},
)


def test_a_key_names_the_instance_that_holds_it():
    """The first segment of a ref is the agent. Without it, `dir` would be a
    plugin id shared by three machines and a read would go to whichever
    answered first."""
    assert channel.SocketTransport.split(
        "/content/labor/vorhaben-1/messwerte/a.csv") \
        == ("labor", "vorhaben-1/messwerte/a.csv")
    assert channel.SocketTransport.split("laptop/a.pdf") == ("laptop", "a.pdf")


def test_a_holder_that_is_not_connected_is_a_read_that_fails_clearly():
    """Not reachable is not "not there". The message says which holder, because
    the answer to it is to go and switch that machine on."""
    transport = channel.SocketTransport()
    with pytest.raises(channel.ChannelError, match="labor"):
        list(transport.get_bytes("dir", "/content/labor/a.csv"))


def test_reconciliation_reads_a_missing_holder_as_no_answer():
    """`head_bytes` returning None means "I do not know", which is what keeps a
    lost VPN connection from being read as a corpus of deleted files."""
    transport = channel.SocketTransport()
    assert transport.head_bytes("dir", "/content/labor/a.csv") is None


def test_a_read_only_directory_refuses_a_write():
    """Read-only is a property of the DIRECTORY and not of the machine: the
    same agent mirrors an archive nobody may touch and a folder people work
    in, and the write has to know which of the two it landed in."""
    channel.register(_connection(uploads=True, roots=ROOTS))
    transport = channel.SocketTransport()
    with pytest.raises(channel.ChannelError, match="does not allow upload"):
        transport.put_bytes("dir", "/content/labor/archiv/a.csv", b"x")


def test_what_a_directory_allows_is_what_it_listed():
    instance = _connection(uploads=True, roots=ROOTS).instance
    assert instance.permits("berichte/2026/a.pdf", "upload")
    assert instance.permits("berichte", "delete")
    # Granted two of three, and the third is not implied by them.
    assert not instance.permits("berichte/a.pdf", "rename")
    assert not instance.permits("archiv/a.pdf", "upload")


def test_a_directory_nobody_offers_permits_nothing():
    """A binding whose directory fell out of the agent's configuration — or
    was renamed on the share — is one nothing may be written into. The files
    already in the corpus stay readable; that is a different question."""
    instance = _connection(uploads=True, roots=ROOTS).instance
    assert instance.offer("fremd/a.pdf") is None
    assert not instance.permits("fremd/a.pdf", "upload")


def test_the_deeper_offer_decides():
    """An agent that offers a share AND a directory inside it means the
    directory's answer for a file inside the directory — a more specific rule
    beats a general one here as everywhere else."""
    instance = _connection(roots=(
        {"path": "share", "write": []},
        {"path": "share/entwurf", "write": ["upload"]},
    )).instance
    assert instance.permits("share/entwurf/a.pdf", "upload")
    assert not instance.permits("share/andere/a.pdf", "upload")


def test_the_instances_of_one_plugin_are_several():
    """`dir` is a KIND of holder; the laptop and the file server are two of
    them, connected at once."""
    channel.register(_connection("laptop"))
    channel.register(_connection("fileserver"))
    channel.register(_connection("pdf-1", plugin_id="pdf"))
    assert {c.instance.instance_id for c in channel.for_plugin("dir")} \
        == {"laptop", "fileserver"}
    assert len(channel.instances()) == 3
    assert len(channel.instances("dir")) == 2


def test_a_reconnect_replaces_the_dead_socket():
    """A laptop that closed and came back is the same instance. Whoever was
    waiting on the old socket is told, rather than waiting for a timeout."""
    first = _connection("laptop")
    channel.register(first)
    waiting: list = []
    first._streams["abc"] = _Recorder(waiting)
    channel.register(_connection("laptop"))
    assert channel.get("laptop") is not first
    assert waiting and isinstance(waiting[0], channel.ChannelError)


def test_disconnecting_stops_everyone_waiting():
    connection = _connection("laptop")
    channel.register(connection)
    waiting: list = []
    connection._streams["abc"] = _Recorder(waiting)
    channel.unregister(connection)
    assert channel.get("laptop") is None
    assert waiting and isinstance(waiting[0], channel.ChannelError)


class _Recorder:
    """Stands in for the transfer a reading thread drains."""

    def __init__(self, into):
        self._into = into

    def finish(self, outcome):
        self._into.append(outcome)
