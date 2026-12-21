"""Which models the pickers offer (2026-12-16).

The catalogue (`GET /api/models`) is whatever the model store and the shared
services hold, and a store shared with other tools holds far more than this one
works with: OCR models, extraction models, coders, models too large to run.
The offer narrows it per slot, as an installation setting kept by the global
admin:

  * `chat` — the language models: the composer, the settings dialog, the
    evaluation planner and every `model` parameter of a step;
  * `vision` — the models that see: every `vision_model` parameter;
  * `embedding` — the embedders: every `embed_model` parameter.

A slot the setting does not name offers every model that qualifies for it by
its capabilities (`backend.api.routes.models._split`); a list offers exactly
those of its names the catalogue holds, `[]` nothing. What the offer hides is
named in `withheld`, so that a step that names a hidden model is not said to
name a model nobody serves.

Display only: a turn or a step that names a hidden model still runs. What
leaves the house is refused elsewhere (`llm.is_external`), not here.
"""
from __future__ import annotations

import json
from typing import Any

from backend.data import app_settings

#: The `app_settings` key, JSON `{slot: [names]}`.
SETTING = "model_offer"
#: Slot → the list of the catalogue it narrows.
SLOTS = {"chat": "models", "vision": "vision_models",
         "embedding": "embedding_models"}


def clean(raw: Any) -> dict[str, list[str]] | None:
    """`{slot: [names]}` from a request body or the stored JSON; None when it
    is not of that shape. A slot given as null is left out (every model that
    qualifies); names are stripped, empty ones and repeats dropped."""
    if not isinstance(raw, dict) or set(raw) - set(SLOTS):
        return None
    out: dict[str, list[str]] = {}
    for slot, names in raw.items():
        if names is None:
            continue
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            return None
        out[slot] = list(dict.fromkeys(n.strip() for n in names if n.strip()))
    return out


def read(conn: Any = None) -> dict[str, list[str]]:
    """The stored offer; a malformed value offers everything rather than
    nothing."""
    try:
        raw = json.loads(app_settings.get_setting(SETTING, conn) or "{}")
    except ValueError:
        return {}
    return clean(raw) or {}


def write(offer: dict[str, list[str]], conn: Any = None) -> None:
    app_settings.set_setting(
        SETTING, json.dumps(offer, ensure_ascii=False, sort_keys=True)
        if offer else "", conn)


def apply(split: dict, offer: dict[str, list[str]]) -> dict:
    """The catalogue's lists narrowed by the offer, plus `withheld`: every
    name the offer hides from at least one list, sorted — the catalogue holds
    it, so a step naming it there is not naming a model nobody serves."""
    out = dict(split)
    withheld: set[str] = set()
    for slot, key in SLOTS.items():
        if slot not in offer:
            continue
        keep = set(offer[slot])
        entries = split.get(key) or []
        out[key] = [e for e in entries if e["name"] in keep]
        withheld |= {e["name"] for e in entries if e["name"] not in keep}
    out["withheld"] = sorted(withheld)
    return out


__all__ = ["SETTING", "SLOTS", "apply", "clean", "read", "write"]
