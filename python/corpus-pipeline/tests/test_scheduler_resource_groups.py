from types import SimpleNamespace

from mpa_corpus import scheduler
from mpa_corpus.config import EngineConfig


def candidate(key, model=None):
    return {"node": {"step_key": key}, "model": model}


def configure(monkeypatch, groups=()):
    monkeypatch.setattr(scheduler.runtime, "config", lambda: EngineConfig(
        scheduler_resource_groups=groups))
    monkeypatch.setattr(scheduler.runtime, "chat", lambda: SimpleNamespace(
        service_of=lambda model: "service:" + model))
    monkeypatch.setattr(scheduler, "background_paused", lambda: False)


def test_models_on_the_same_gpu_cannot_overlap(monkeypatch):
    configure(monkeypatch, (("caption", "card4"), ("deep", "card4"),
                            ("embedding", "card3")))
    active = [candidate("describe", "deep")]
    assert not scheduler._can_dispatch(candidate("caption", "caption"), active, 6)
    assert not scheduler._can_dispatch(candidate("analyze", "deep"), active, 6)
    assert scheduler._can_dispatch(candidate("embed", "embedding"), active, 6)
    assert scheduler._can_dispatch(candidate("parse"), active, 6)


def test_unmapped_models_keep_their_service_slots(monkeypatch):
    configure(monkeypatch)
    active = [candidate("describe", "deep")]
    assert scheduler._can_dispatch(candidate("caption", "caption"), active, 6)
    assert not scheduler._can_dispatch(candidate("analyze", "deep"), active, 6)
    assert scheduler._resource_of(candidate("parse")) == "cpu"


def test_resource_names_cannot_consume_cpu_slots(monkeypatch):
    configure(monkeypatch, (("deep", "cpu"), ("caption", "cpu")))
    active = [candidate("describe", "deep"), candidate("parse")]
    assert scheduler._resource_of(candidate("describe", "deep")) == "gpu:cpu"
    assert not scheduler._can_dispatch(candidate("caption", "caption"), active, 6)
    assert scheduler._can_dispatch(candidate("split"), active, 2)
    assert not scheduler._can_dispatch(candidate("split"), active, 1)


def test_grouping_preserves_shared_result_exclusion(monkeypatch):
    configure(monkeypatch, (("deep", "card4"), ("embedding", "card3")))
    assert not scheduler._can_dispatch(candidate("shared", "embedding"),
                                       [candidate("shared", "deep")], 6)


def test_pause_blocks_grouped_work(monkeypatch):
    configure(monkeypatch, (("deep", "card4"),))
    monkeypatch.setattr(scheduler, "background_paused", lambda: True)
    assert not scheduler._can_dispatch(candidate("describe", "deep"), [], 6)


def test_each_plugin_is_a_resource_of_its_own(monkeypatch):
    """A long slice of one plugin does not hold off the steps of another, nor
    the host's own: each takes `scheduler_cpu_slots` slices beside the rest."""
    configure(monkeypatch)

    def step(key, kind):
        return {"node": {"step_key": key, "kind": kind}, "model": None}

    figures = step("figures", "pdf:figures")
    assert scheduler._resource_of(figures) == "plugin:pdf"
    assert scheduler._resource_of(step("route", "route.file")) == "cpu"
    active = [figures]
    assert scheduler._can_dispatch(step("sections", "office:sections"), active, 1)
    assert scheduler._can_dispatch(step("route", "route.file"), active, 1)
    assert not scheduler._can_dispatch(step("extract", "pdf:extract"), active, 1)
    assert scheduler._can_dispatch(step("extract", "pdf:extract"), active, 2)
