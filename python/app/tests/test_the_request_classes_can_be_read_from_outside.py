"""The numbers of the request classes can be read from outside (2026-09-25).

`llm.degenerate_stats()` (vllm#55766: hits, retried, recovered, failed) and
`llm.lane_status()` (the batch lanes: bound, in flight, waiting, waits) were
counted and never read — the comment promised the rate "visible", and a
pipeline slice held in a batch lane was a blocking phase nobody could see.
`GET /api/admin/llm-status` is where an operator reads them, together with
the live swarms against their cap. Admin only.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from backend.api.routes import models as models_route
from backend.services import llm
from backend.services.agentgraph import config as C
from backend.services.agentgraph import swarm_control as SC


@pytest.fixture()
def admin(monkeypatch):
    monkeypatch.setattr(models_route, "require_admin",
                        lambda request, *a, **k: {"username": "chef"})


def test_the_counters_and_lanes_are_there(admin, monkeypatch):
    monkeypatch.setattr(llm, "_degenerate_counts",
                        {"hits": 3, "retried": 3, "recovered": 2, "failed": 1})
    monkeypatch.setattr(llm, "BATCH_LANES", {"qwen38-chat-server": (2, 4)})
    monkeypatch.setattr(C, "SWARM_MAX_ACTIVE", 2)
    llm.reset_lanes()
    SC.reset()
    try:
        with llm.batch_lane("qwen38-chat-server", "batch"):
            status = models_route.api_llm_status(request=None)
    finally:
        llm.reset_lanes()
    assert status["degenerate"] == {"hits": 3, "retried": 3, "recovered": 2,
                                    "failed": 1}
    lane = status["lanes"]["qwen38-chat-server"]
    assert (lane["day"], lane["night"], lane["inflight"]) == (2, 4, 1)
    assert lane["served"] == 1 and lane["waits"] == 0
    assert isinstance(status["night"], bool)
    assert status["swarms"] == {"active": 0, "cap": 2}


def test_without_lanes_the_list_is_empty(admin, monkeypatch):
    monkeypatch.setattr(llm, "BATCH_LANES", {})
    llm.reset_lanes()
    assert models_route.api_llm_status(request=None)["lanes"] == {}


def test_it_is_for_admins(monkeypatch):
    def refuse(request, *a, **k):
        raise HTTPException(status_code=403, detail="no")

    monkeypatch.setattr(models_route, "require_admin", refuse)
    with pytest.raises(HTTPException) as err:
        models_route.api_llm_status(request=None)
    assert err.value.status_code == 403
