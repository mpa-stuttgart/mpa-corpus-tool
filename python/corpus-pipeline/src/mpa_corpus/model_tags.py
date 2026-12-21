"""Model tags: a name a step uses, pointing at a model that can be moved.

A step that names `@default-vlm` instead of a model spends whatever model the
tag points at when it runs. Moving the tag changes every such step at once,
and it recomputes NOTHING: the step key reads the node's stored parameters, and
those say `@default-vlm` before and after (`graph.step_key`). Results already
computed stay as they are; what is computed from the move on uses the new
model. That is the point of a tag, and its price — a step's results may come
from two models, and only the time they were written says which.

Not for embedding models. A vector space is one model: moving it without
recomputing would put two spaces in one index, and retrieval would compare
vectors that have no relation to each other, silently. An `embed_model`
parameter keeps naming a model, and `graph.validate` refuses a tag there.

The tags are an installation setting (`SETTING`, JSON `{name: model}`), edited
by the global admin. A tag nobody defined resolves to itself, so the step fails
on an unknown model and the editor names it (`models.model_warnings`), rather
than falling back to a model nobody chose.
"""
from __future__ import annotations

import json
import time
from typing import Any

#: Where a value is a tag rather than a model name.
PREFIX = "@"
#: The `app_settings` key holding the tags.
SETTING = "model_tags"
#: Parameter types a tag may stand in (`nodes.Param.type`). Not
#: `embed_model` — see the module docstring.
TAGGABLE = ("model", "vision_model")

_CACHE_S = 5.0
_cache: dict[str, Any] = {"at": 0.0, "tags": {}}


def is_tag(value: object) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX) and len(value) > 1


def parse(raw: str | None) -> dict[str, str]:
    """The stored JSON as `{name: model}`, names without the prefix; anything
    malformed is dropped rather than raised."""
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for name, model in data.items():
        name = str(name).strip().lstrip(PREFIX)
        model = str(model or "").strip()
        if name and model and not model.startswith(PREFIX):
            out[name] = model
    return out


def tags(conn: Any = None, fresh: bool = False) -> dict[str, str]:
    """Every tag with its model. Read at most every `_CACHE_S` — this is asked
    per node on every scheduler tick."""
    now = time.time()
    if not fresh and now - _cache["at"] < _CACHE_S:
        return dict(_cache["tags"])
    from mpa_corpus import settings
    value = parse(settings.get_setting(SETTING, conn))
    _cache.update(at=now, tags=value)
    return dict(value)


def forget() -> None:
    """Drop the cached tags — after they were written."""
    _cache.update(at=0.0, tags={})


def resolve(value: object, conn: Any = None) -> object:
    """The model a parameter value stands for: a tag's model, else the value."""
    if not is_tag(value):
        return value
    return tags(conn).get(str(value)[len(PREFIX):], value)


def resolve_params(kind: str, params: dict, conn: Any = None) -> dict:
    """Effective params with every tag in a model parameter resolved — what a
    step RUNS with. Never what it is keyed by."""
    from mpa_corpus import nodes as node_types
    try:
        nt = node_types.get(kind)
    except KeyError:
        return params
    out = dict(params)
    for name, spec in nt.params.items():
        if spec.type in TAGGABLE and is_tag(out.get(name)):
            out[name] = resolve(out[name], conn)
    return out


__all__ = ["PREFIX", "SETTING", "TAGGABLE", "forget", "is_tag", "parse",
           "resolve", "resolve_params", "tags"]
