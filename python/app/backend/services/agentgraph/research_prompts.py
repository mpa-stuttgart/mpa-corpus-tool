"""What a group tells its research agent (2026-10-21).

The model-facing prompts of a research were written for one department: they
named its archive, the size of its holdings and its subject, and took two of
its material designations as the examples of what the search expands. The
tool serves
the whole MPA now, and a group is a department doing different work — so the
defaults in the catalogues say nothing about any one department, and every
prompt below is the group's to rewrite, per language (`SETTING`, stored per
domain like the group's other settings, `mpa_corpus.domains.setting_key`).

Most groups write one thing: what their holdings are and who reads the
answers (`HOLDINGS`). Every default names it as `{holdings}`, which renders as
one more sentence where it stands (`agent.holdings`) or as nothing while the
group has not described its holdings.

A text names its placeholders as `{name}`. Only the names its prompt declares
(`Prompt.fills`, and `{holdings}`) are filled in; every other brace belongs to
the text — a JSON example in a prompt needs no doubling. The catalogue
defaults are str.format templates (doubled braces), so they are undoubled once
before they are filled the same way (`default_text`).

The prompts are read where they are sent, by the group the turn carries
(`access.GROUP` in its filters). A short cache keeps the citation check, which
asks once per claim, from reading the table two dozen times a pass; a save
clears it (`forget`). An edit counts from the next call — except for the
lead's standing instruction, which is the first message of a thread and stays
what it was for that conversation.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass

_log = logging.getLogger(__name__)

#: The `app_settings` name of a group's prompts (`<name>@<domain>` for every
#: group but the default one).
SETTING = "research_prompts"
#: The placeholder every prompt may use: the group's description of its holdings.
HOLDINGS = "holdings"
#: The languages a group writes its prompts in, and the session language each
#: stands for (`backend.i18n.normalize`).
LANGUAGES = {"de": "de", "en": "en-US"}
#: How long a group's prompts are read from memory before the table again.
CACHE_S = 10.0
#: The most a text may run to — a standing instruction is long, a book is not.
MAX_CHARS = 40_000

_NAME = re.compile(r"\{([a-z_]+)\}")


@dataclass(frozen=True)
class Prompt:
    """One prompt a group may rewrite.

    `slug` names it in the page's catalogue, `table` says which catalogue holds
    its default (`i18n` = `backend.i18n`, `engine` = `agentgraph.config.S`),
    `fills` the placeholders the sender fills in besides `{holdings}`."""
    key: str
    slug: str
    table: str
    fills: tuple[str, ...] = ()


#: In the order the page lists them: what the person meets first, first.
PROMPTS: tuple[Prompt, ...] = (
    Prompt("agent.system_prompt", "lead", "i18n", ("max_steps",)),
    Prompt("subagent.system", "worker", "engine"),
    Prompt("stand.system", "stand", "engine"),
    Prompt("verify.system", "verify", "engine"),
    Prompt("verify.mend", "mend", "engine"),
    Prompt("ledger.system", "ledger", "engine"),
    Prompt("agent.progress_ask", "progress", "i18n"),
    Prompt("agent.swarm.narrate_worker_prompt", "narrateWorker", "i18n"),
    Prompt("agent.swarm.narrate_overview_prompt", "narrateOverview", "i18n"),
    Prompt("attach.image_prompt", "picture", "i18n"),
)
BY_KEY = {p.key: p for p in PROMPTS}


def _lang_of(lang: str | None) -> str:
    """The profile language a session language reads: "de" or "en"."""
    from backend.i18n import normalize
    return "en" if normalize(lang).startswith("en") else "de"


def default_text(key: str, lang: str | None) -> str:
    """The catalogue's text of a prompt for a session language, with its
    braces undoubled — the form a group's own text is written in."""
    from backend.i18n import _LOCALES, DEFAULT, normalize
    from backend.services.agentgraph.config import S

    prompt = BY_KEY[key]
    if prompt.table == "i18n":
        code = normalize(lang)
        raw = _LOCALES[code].get(key) or _LOCALES[DEFAULT].get(key, key)
    else:
        raw = S(key, lang or "de")
    return raw.replace("{{", "{").replace("}}", "}")


# -- the stored profile --------------------------------------------------------

_cache: dict[int | None, tuple[float, dict]] = {}
_cache_lock = threading.Lock()


def setting_key(conn, group_id: int | None) -> str:
    """Where a group's prompts are stored: per group (`research_prompts@<id>`);
    the bare name for no group, which is never written."""
    from backend.data import access
    from mpa_corpus import domains
    return domains.setting_key(SETTING, access.own_domain_of_group(conn, group_id))


def empty() -> dict:
    return {HOLDINGS: {}, "prompts": {}}


def _parse(raw: str | None) -> dict:
    """A stored profile, or an empty one for nothing or something unreadable."""
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return empty()
    if not isinstance(data, dict):
        return empty()
    holdings = {lang: str(text) for lang, text in
                (data.get(HOLDINGS) or {}).items()
                if lang in LANGUAGES and str(text).strip()}
    prompts = {}
    for key, texts in (data.get("prompts") or {}).items():
        if key not in BY_KEY or not isinstance(texts, dict):
            continue
        own = {lang: str(text) for lang, text in texts.items()
               if lang in LANGUAGES and str(text).strip()}
        if own:
            prompts[key] = own
    return {HOLDINGS: holdings, "prompts": prompts}


def read(conn, group_id: int | None) -> dict:
    """A group's profile as stored, from the table."""
    from backend.data import app_settings
    return _parse(app_settings.get_setting(setting_key(conn, group_id), conn))


def write(conn, group_id: int | None, profile: dict) -> None:
    """Store a group's profile (already checked, `check`) and forget the
    cached one. An empty profile is stored as nothing."""
    from backend.data import app_settings
    clean = _parse(json.dumps(profile))
    value = json.dumps(clean, ensure_ascii=False) \
        if clean[HOLDINGS] or clean["prompts"] else ""
    app_settings.set_setting(setting_key(conn, group_id), value, conn)
    conn.commit()
    forget()


def forget() -> None:
    with _cache_lock:
        _cache.clear()


def profile(group_id: int | None) -> dict:
    """A group's profile, from memory when it was read within `CACHE_S`.
    Never raises: a table that cannot be read is the defaults."""
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(group_id)
    if hit is not None and now - hit[0] < CACHE_S:
        return hit[1]
    from backend.data import connect
    try:
        conn = connect()
        try:
            found = read(conn, group_id)
        finally:
            conn.close()
    except Exception:   # noqa: BLE001 -- a prompt is never worth a failed call
        _log.warning("the prompts of group %s could not be read — the"
                     " defaults go out", group_id, exc_info=True)
        found = empty()
    with _cache_lock:
        _cache[group_id] = (now, found)
    return found


# -- rendering -----------------------------------------------------------------

def fill(text: str, values: dict) -> str:
    """Put the declared values into a text; every other brace stays."""
    return _NAME.sub(lambda m: str(values[m.group(1)])
                     if m.group(1) in values else m.group(0), text)


def holdings_sentence(group_id: int | None, lang: str | None) -> str:
    """What `{holdings}` renders as: the group's description, led in and
    closed like a sentence so the text around it reads on — or nothing."""
    from backend.i18n import t
    own = " ".join(profile(group_id)[HOLDINGS].get(_lang_of(lang), "").split())
    if not own:
        return ""
    if own[-1] not in ".!?":
        own += "."
    return t("agent.holdings", lang, text=own)


def pipeline_sentence(group_id: int | None) -> str:
    """What `{holdings}` renders as in a PIPELINE prompt (2026-11-30,
    `mpa_corpus.holdings`): the group's description in German, the language
    the pipeline prompts are written in, else its English one — led in like
    the research prompts' — or nothing. Read fresh from the table: it goes
    into step keys, and a cached text from another process would key a save
    with yesterday's description."""
    from backend.data import connect
    try:
        conn = connect()
        try:
            stored = read(conn, group_id)[HOLDINGS]
        finally:
            conn.close()
    except Exception:   # noqa: BLE001 -- the engine's port says "" then
        _log.warning("the holdings of group %s could not be read", group_id,
                     exc_info=True)
        return ""
    return pipeline_sentence_of(stored)


def pipeline_sentence_of(holdings: dict) -> str:
    """`pipeline_sentence` for a description in hand (`{"de": …, "en": …}`)
    — what a preview renders before anything is stored."""
    from backend.i18n import t
    own = " ".join((holdings.get("de") or holdings.get("en") or "").split())
    if not own:
        return ""
    if own[-1] not in ".!?":
        own += "."
    return t("agent.holdings", "de", text=own)


def store_holdings(conn, group_id: int | None, holdings: dict) -> dict:
    """Store a group's description (already checked, `check`), keep its
    prompts, and bring its pipelines to it: where the sentence a pipeline
    prompt reads changes, the group's own pipelines are re-keyed
    (`mpa_corpus.holdings.rekey_domain`) — the installation's for group
    None. Returns what was re-keyed (`{"pipelines", "steps"}`)."""
    from backend.data import access
    from mpa_corpus import holdings as pipeline_holdings
    profile_now = read(conn, group_id)
    before = pipeline_sentence_of(profile_now[HOLDINGS])
    write(conn, group_id, {HOLDINGS: holdings, "prompts": profile_now["prompts"]})
    if pipeline_sentence_of(holdings) == before:
        return {"pipelines": 0, "steps": []}
    domain = access.own_domain_of_group(conn, group_id)
    moved = pipeline_holdings.rekey_domain(conn, domain)
    conn.commit()
    return moved


def holdings_preview(conn, group_id: int | None, holdings: dict) -> list[dict]:
    """Which steps storing `holdings` would re-key, without writing."""
    from backend.data import access
    from mpa_corpus import holdings as pipeline_holdings
    if pipeline_sentence_of(holdings) == pipeline_sentence_of(read(conn, group_id)[HOLDINGS]):
        return []
    return pipeline_holdings.preview(conn, access.own_domain_of_group(conn, group_id),
                                     pipeline_sentence_of(holdings))


def text(key: str, lang: str | None, group_id: int | None = None,
         **values) -> str:
    """The prompt `key` as it goes out for this group and language: the
    group's own text, else the catalogue's, with its placeholders filled."""
    own = profile(group_id)["prompts"].get(key, {}).get(_lang_of(lang))
    raw = own if own is not None else default_text(key, lang)
    return fill(raw, {**values, HOLDINGS: holdings_sentence(group_id, lang)})


# -- checking what a group writes ----------------------------------------------

class Invalid(ValueError):
    """A text a group may not store, with what is wrong (`reason`, `detail`)."""

    def __init__(self, reason: str, **detail):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def check(raw: dict) -> dict:
    """A profile as a group sent it, reduced to what is stored: unknown keys
    and languages dropped, empty texts and texts equal to the default dropped
    (so a later default reaches a group that never changed it). Raises
    `Invalid` for a placeholder the prompt does not fill or a text too long."""
    if not isinstance(raw, dict):
        raise Invalid("shape")
    out = empty()
    for lang, value in (raw.get(HOLDINGS) or {}).items():
        if lang not in LANGUAGES or not str(value or "").strip():
            continue
        value = str(value).strip()
        if len(value) > MAX_CHARS:
            raise Invalid("too_long", key=HOLDINGS, lang=lang, max=MAX_CHARS)
        out[HOLDINGS][lang] = value
    for key, texts in (raw.get("prompts") or {}).items():
        prompt = BY_KEY.get(key)
        if prompt is None or not isinstance(texts, dict):
            continue
        allowed = set(prompt.fills) | {HOLDINGS}
        for lang, value in texts.items():
            if lang not in LANGUAGES or value is None:
                continue
            value = str(value)
            if not value.strip() or value.strip() == \
                    default_text(key, LANGUAGES[lang]).strip():
                continue
            if len(value) > MAX_CHARS:
                raise Invalid("too_long", key=key, lang=lang, max=MAX_CHARS)
            for name in _NAME.findall(value):
                if name not in allowed:
                    raise Invalid("placeholder", key=key, lang=lang, name=name,
                                  allowed=", ".join(
                                      "{" + n + "}" for n in sorted(allowed)))
            out["prompts"].setdefault(key, {})[lang] = value
    return out


def page(conn, group_id: int | None) -> dict:
    """What the group's prompt page shows: per prompt its placeholders, the
    catalogue's text and the group's own in each language."""
    stored = read(conn, group_id)
    return {
        "languages": list(LANGUAGES),
        "holdings": {lang: stored[HOLDINGS].get(lang, "") for lang in LANGUAGES},
        "prompts": [{
            "key": p.key, "slug": p.slug,
            "fills": [HOLDINGS, *p.fills],
            "default": {lang: default_text(p.key, code)
                        for lang, code in LANGUAGES.items()},
            "own": {lang: stored["prompts"].get(p.key, {}).get(lang)
                    for lang in LANGUAGES},
        } for p in PROMPTS],
    }


__all__ = ["BY_KEY", "HOLDINGS", "Invalid", "LANGUAGES", "PROMPTS", "Prompt",
           "SETTING", "check", "default_text", "fill", "forget",
           "holdings_sentence", "page", "profile", "read", "text", "write"]
