"""A step that threw once ranks last — and not for ever.

Failure sorting before the score is right and is what keeps a permanently
broken step from taking the slot every time its hold lapses. What it cannot
also mean is a life sentence: a streak is only cleared by a slice of the step's
OWN that gets through, and behind a healthy step with a five-figure backlog the
benched one never gets a slot to have one on.

And a throw that was the ENVIRONMENT's does not bench it at all — the second
test below. `PluginUnreachable` says the plugin could not be asked, or could not
reach the host back; that is true of every step in that second and says nothing
about this one.

Seen on the deployed instance: one slice of `pdf:transcribe` threw while the
backend was rolling — the plugin fetched its file through a service that still
pointed at the terminating pod — and eleven thousand pages then waited behind a
`vision.describe` with ten thousand crops to get through, on a failure that was
over before it was recorded. The strip showed one lane moving and nothing else,
for four and a half hours, with no reason anywhere that said why.
"""
from __future__ import annotations

import pytest

from mpa_corpus import graph as pipelines, runs
from mpa_corpus import scheduler as analysis_worker
from mpa_corpus import work as work_mod
from mpa_corpus.testing import demo_graph as _graph

#: Two model steps of the demo graph, with the shape the live instance had: the
#: one that stumbles is also the one with the LARGER backlog, so nothing but the
#: failure sort can be putting it behind the other.
#:
#: `meta` stands in for the transcription. The step that actually stumbled is
#: `pdf:transcribe`, and it is not schedulable in this suite for a reason of its
#: own — its plugin is a stand-in with no address, so it never reaches the
#: ranking at all (`plugin_unreachable`). What is under test is the ranking, and
#: to that a model step is a model step.
BACKLOG = {"meta": 11331, "describe": 9697}
WARM = {"qwen3.6:35b-a3b", "qwen3:32b"}


@pytest.fixture
def ranked(db, monkeypatch):                                     # noqa: F811
    """`_candidates`, ready to be asked for the order it hands the slot out
    in."""
    conn = db.connect()
    nodes, edges = _graph()
    pipeline = pipelines.create(conn, "Zwei Modellschritte", nodes, edges)
    run = runs.start(conn, pipeline)
    monkeypatch.setattr(
        work_mod, "pending_count",
        lambda c, pl, n, active=False, cap=None: BACKLOG.get(n["node_id"], 0))
    analysis_worker._failing.clear()

    def order() -> list[str]:
        cands, _ = analysis_worker._candidates(conn, WARM, False)
        return [c["node"]["node_id"] for c in cands]

    try:
        yield run, order
    finally:
        analysis_worker._failing.clear()
        conn.close()


def test_a_stumble_does_not_bench_a_step_for_ever(ranked, monkeypatch):
    run, order = ranked
    assert order()[0] == "meta", "the larger backlog leads while healthy"

    # The roll: one slice throws, and the step goes behind the healthy one even
    # though its pile is bigger. That much is the rule working.
    cand = {"run_id": run["id"], "node": {"node_id": "meta"},
            "pipeline": {"name": "Zwei Modellschritte"}}
    first_wait = analysis_worker._hold_after_failure(
        cand, RuntimeError("connection refused"))
    assert first_wait == analysis_worker.STEP_BACKOFF_S[0]

    now = [analysis_worker.time.time()]
    monkeypatch.setattr(analysis_worker.time, "time", lambda: now[0])

    # Past the hold, so it is offered again — but last, which is the whole
    # point: a wasted slice must not cost the healthy step its slot.
    now[0] += first_wait + 1
    assert order() == ["describe", "meta"]

    # Past the staleness. The observation has expired: nobody has seen this
    # step fail for half an hour, because nobody has let it try. It leads on
    # its backlog again and gets one slice to prove the condition is gone.
    now[0] += analysis_worker.STREAK_STALE_S
    assert order()[0] == "meta"

    # And the count itself survived: if the condition is still there, the next
    # stumble waits the longer time the first one earned, rather than starting
    # over at a minute.
    assert analysis_worker._hold_after_failure(
        cand, RuntimeError("connection refused")) \
        == analysis_worker.STEP_BACKOFF_S[1]


def test_a_failure_of_the_environment_does_not_bench_a_step(ranked, monkeypatch):
    """`PluginUnreachable` holds the step and leaves its PLACE alone.

    Measured three times in one morning, always one second after the process
    came up: the worker starts, hands the plugin a slice, the plugin fetches
    its file back through the host's service — and the service has no ready
    endpoint yet, because the pod doing the asking is the pod still starting.
    The step that happened to be first lost half an hour for it, and every
    other step would have hit the same wall in the same second.

    The hold still happens and the WAIT still grows: a condition that does not
    clear must not burn a slice a minute, whoever is at fault.
    """
    from mpa_corpus.executors.remote import PluginUnreachable

    run, order = ranked
    assert order()[0] == "meta"

    cand = {"run_id": run["id"], "node": {"node_id": "meta"},
            "pipeline": {"name": "Zwei Modellschritte"}}
    first_wait = analysis_worker._hold_after_failure(
        cand, PluginUnreachable(
            "plugin 'pdf': 503 could not fetch /api/content/46"))
    assert first_wait == analysis_worker.ENV_BACKOFF_S[0]
    held = analysis_worker._held_until(run["id"], "meta")
    assert held is not None and held["transient"] is True
    # Held, so it is out of the ranking altogether while the hold lasts.
    assert "meta" not in order()
    published = analysis_worker.batching()["schedule"]["nodes"][f"{run['id']}:meta"]
    assert published["reason"] == "service_restarting"
    # Not the step's `error` — that paints the card as broken — but what the
    # condition was and since when: a hold is memory, written nowhere, and an
    # outage of half an hour must not read as "temporarily" (2026-10-27).
    assert "error" not in published
    assert published["cause"] == "plugin 'pdf': 503 could not fetch /api/content/46"
    since = published["since"]
    assert since is not None

    now = [analysis_worker.time.time()]
    monkeypatch.setattr(analysis_worker.time, "time", lambda: now[0])

    # Out of the hold and straight back to the front — nothing about this step
    # was broken. Under the rule above it would stand behind `describe` here,
    # for the next half hour.
    now[0] += first_wait + 1
    assert order()[0] == "meta"

    # The wait still climbs, so a lasting outage cannot spin on it — up its
    # OWN ladder, which stops at five minutes (2026-09-08). The step's ladder
    # runs to half an hour to avoid asking a model a question already answered
    # wrongly ten times; retrying an unreachable plugin costs one refused
    # connection, and the long wait is paid by everything downstream AFTER the
    # plugin comes back.
    assert analysis_worker._hold_after_failure(
        cand, PluginUnreachable("still down")) \
        == analysis_worker.ENV_BACKOFF_S[1]
    # The run of throws keeps the moment it began.
    assert analysis_worker._held_until(run["id"], "meta")["since"] == since
    assert max(analysis_worker.ENV_BACKOFF_S) \
        < max(analysis_worker.STEP_BACKOFF_S)


def test_a_success_removes_the_recovered_error_from_status(ranked):
    run, _order = ranked
    cand = {"run_id": run["id"], "node": {"node_id": "meta"},
            "pipeline": {"name": "Zwei Modellschritte"}}
    error = RuntimeError("connection refused")
    analysis_worker._hold_after_failure(cand, error)
    analysis_worker._set("worker", last_error=str(error))

    analysis_worker._clear_failure(cand)

    assert analysis_worker._held_until(run["id"], "meta") is None
    assert analysis_worker.status()["worker"]["last_error"] is None
