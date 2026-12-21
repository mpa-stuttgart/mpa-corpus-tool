"""Central translation catalog for the whole backend (API + services).

One place for every user- and model-facing string, keyed — the backend
counterpart of the frontend i18n (js/app/src/i18n/locales/*). Adding a language
means adding ONE locale module here and registering it below; no grep through
the platform.

Languages match the frontend: 'de' (default) and 'en-US'. `normalize()` folds
any incoming value (query param, request field, Accept-Language-ish string) onto
a supported code, defaulting to German.

Usage:
    from backend.i18n import t
    t("err.doc.unknown", lang)                 # plain message
    t("agent.user_answer", lang, answer="ja")  # template with placeholders

Templates use str.format — literal braces in a value (JSON examples in the LLM
prompts) are doubled ({{ }}) in the locale files, exactly as before the move.
"""
from __future__ import annotations

from . import de, en

# lang code -> flat {key: template} dict. Registering a new language is a
# one-line addition here plus its locale module.
_LOCALES: dict[str, dict[str, str]] = {
    "de": de.MESSAGES,
    "en-US": en.MESSAGES,
}

DEFAULT: str = "de"
LANGUAGES: tuple[str, ...] = tuple(_LOCALES)


def normalize(lang: str | None) -> str:
    """Fold an incoming language onto a supported code (default: German).
    Accepts the exact codes ('de', 'en-US') as well as looser forms ('de-DE',
    'en', 'en-GB', 'EN_us') so a browser Accept-Language value also lands right."""
    if not lang:
        return DEFAULT
    code = lang.strip().replace("_", "-").lower()
    if code in {c.lower() for c in _LOCALES}:
        # Return the canonical spelling (en-US, not en-us)
        return next(c for c in _LOCALES if c.lower() == code)
    primary = code.split("-", 1)[0]
    if primary == "en":
        return "en-US"
    if primary == "de":
        return "de"
    return DEFAULT


def t(key: str, lang: str | None = DEFAULT, /, **kw) -> str:
    """Translate `key` into `lang`, formatting with the given placeholders.
    Falls back to the default language for a missing key, and to the key itself
    if it is unknown everywhere (visible-but-harmless, never a KeyError).

    `key` and `lang` are positional-only: messages are free to use `{key}` or
    `{lang}` as a placeholder of their own (`err.setting.invalid` does), which
    would otherwise collide with these two parameters."""
    lang = normalize(lang)
    template = _LOCALES[lang].get(key)
    if template is None:
        template = _LOCALES[DEFAULT].get(key, key)
    return template.format(**kw) if kw else template
