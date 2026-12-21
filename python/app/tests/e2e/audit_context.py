"""What every UI audit sets up before the first page loads.

Guided tours start on a surface's first visit (docs/develop/guided-tours.md §4).
A tour popover floats over the page by design; measured as part of the page it
reads as an overlap, a focus trap or a scroll jump that a reader meets once and
never again. The audits therefore see the app as a returning reader does: with
unprompted tours switched off, which is the reader's own setting
(`STORAGE_KEYS.toursAuto`). The question mark still opens every tour, so a probe
that wants one asks for it.
"""
from __future__ import annotations

NO_AUTO_TOURS = "try { localStorage.setItem('mpa-tours-auto', 'false'); } catch (e) {}"


def quiet_context(browser, **options):
    """A browser context in which no tour starts on its own."""
    context = browser.new_context(**options)
    context.add_init_script(NO_AUTO_TOURS)
    return context
