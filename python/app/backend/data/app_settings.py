"""App settings (table app_settings) — configuration editable at runtime.

A small key/value configuration stored in the index that the operator changes
through the admin UI: which VLM model analyses the documents, which model pulls
the metadata, whether the VLM worker / the OCR is paused, the OCR language.

Distinction from the env configuration (backend.data.store.config): that one
describes the deployment (backend choice, paths, tokens) and only changes on a
restart; these values the user changes while it runs. The env values are the
defaults — when no value is in the table, the env default applies (or the
fallback set here). That way an unconfigured instance stays fully functional.

Cross-backend: plain standard SQL (no FTS), runs unchanged over SQLite and the
Postgres wrapper (INSERT OR REPLACE -> ON CONFLICT, see store.db_postgres).
"""
from __future__ import annotations

import os

from backend.data import connect

# Key -> default. Where a matching env variable exists, it is the default (in
# lockstep with vlm.py / metadata.py, so a pure env setup keeps working as
# before). Only these keys are valid (write protection in set_setting).
DEFAULTS: dict[str, str] = {
    "vlm_model": os.environ.get("MPA_VLM_MODEL", "qwen3.6:35b-a3b"),
    "meta_model": os.environ.get("MPA_META_MODEL", "qwen3.8-unsloth:27b-q8_0"),
    # "1" = hold every step that spends a MODEL, so the GPU goes to the live
    # chat; everything that needs no model carries on. Which steps those are is
    # a property of the kind (`NodeType.model_param`) — there used to be a
    # second toggle beside this one for the OCR step alone, and an OCR language
    # here as well, both of which belong to the node that does the work.
    "models_paused": "0",
    # Primary analysis pipeline (pipelines.id) — the state the app works with
    # live: search, filters and chat see its data. Empty = the oldest pipeline.
    # vlm_model/meta_model above are since then only the starting values the
    # first pipeline is built from.
    "active_pipeline_id": "",
    # The adopted data state (pipeline_runs.id): the run a research retrieves
    # against unless it names another one. Set ONLY by a deliberate act in the
    # runs page — a finishing run never moves it, because which state is the
    # better one is decided by comparing them, not by being newest. Empty = the
    # primary pipeline's head, as before there were runs to choose from.
    "active_run_id": "",
    # The analysis levels a project, folder or file is set to — names,
    # descriptions and the aspects each stands for — as an operator edited them
    # (`mpa_corpus.aspects.LEVELS_SETTING`). Empty = the seed's
    # (`graph.SEED_LEVELS`), so a deployment nobody configured follows the seed.
    "aspect_levels": "",
    # The project a chat's paperclip stores its files in
    # (`backend.services.corpus.uploads`), by id so a rename keeps it. Made on
    # first use; its scope is what an uploaded file is analysed for.
    "uploads_project_id": "",
    # The access group a project without one belongs to, and a new project
    # goes into when nobody names one (`backend.data.access`). Made at the
    # first start that has no group.
    # What a group tells its research agent — its holdings and its own text of
    # every model-facing prompt, per language, as JSON
    # (`backend.services.agentgraph.research_prompts`). Empty = the catalogue's.
    "research_prompts": "",
    # Model tags as JSON `{name: model}` (`mpa_corpus.model_tags`): a step
    # naming `@name` spends the tag's model, and moving the tag recomputes
    # nothing. Installation-wide, edited by the global admin.
    "model_tags": "",
    # Which models the pickers offer, per slot, as JSON `{slot: [names]}`
    # (`backend.data.model_offer`); a slot not named offers every model that
    # qualifies. Installation-wide, edited by the global admin.
    "model_offer": "",
    # Whether a scope has search rings of its own ("1"), which then stand in
    # `search_rings`; empty = the installation's (a group) or the shipped ones
    # (the installation). `backend.data.search.rings`.
    "search_rings": "",
    # Whether a group's members may use the direct comparison ("1"); its
    # admins and the global admin always may (2026-12-14,
    # `backend.data.access.may_compare`). Per group only: the bare key is
    # read by nobody.
    "comparison_for_members": "",
}


#: The settings a domain (`mpa_corpus.domains`, an access group) holds a value
#: of its own of, stored as `<name>@<domain>`; the bare name is the default
#: group's.
DOMAIN_SETTINGS = frozenset({"active_pipeline_id", "active_run_id",
                             "aspect_levels", "research_prompts",
                             "search_rings", "comparison_for_members"})


def _known(key: str) -> str | None:
    """The DEFAULTS name a key stands for, or None for an unknown key."""
    if key in DEFAULTS:
        return key
    name, sep, domain = key.partition("@")
    if sep and domain.isdigit() and name in DOMAIN_SETTINGS:
        return name
    return None


def get_setting(key: str, conn=None) -> str:
    """One setting value; when it is missing the default from DEFAULTS applies."""
    own = conn is None
    conn = conn or connect()
    try:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    finally:
        if own:
            conn.close()
    if row is not None and row["value"] is not None:
        return row["value"]
    return DEFAULTS.get(_known(key) or key, "")


def get_settings(conn=None) -> dict[str, str]:
    """All known settings, defaults overlaid with the stored values."""
    own = conn is None
    conn = conn or connect()
    try:
        stored = {r["key"]: r["value"] for r in
                  conn.execute("SELECT key, value FROM app_settings")}
    finally:
        if own:
            conn.close()
    return {k: (stored.get(k) if stored.get(k) is not None else d)
            for k, d in DEFAULTS.items()}


def set_setting(key: str, value: str, conn=None) -> None:
    """Set one value. Unknown keys are refused (no arbitrary writing into the
    table through the API)."""
    if _known(key) is None:
        raise KeyError(f"unknown setting: {key!r}")
    own = conn is None
    conn = conn or connect()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
            (key, str(value)))
        conn.commit()
    finally:
        if own:
            conn.close()
