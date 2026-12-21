"""The engine's INFO lines reach the server log, like the backend's.

`_log_backend_info` gave the `backend` tree a handler of its own because
uvicorn configures nothing else, and Python's last-resort handler drops
everything below a warning. The engine's tree, which runs in the same process,
had none: a plugin slice's progress notes (`executors.remote._note`, INFO)
kept the slice alive and were thrown away at the last step, while the
scheduler's warnings beside them got through (2026-12-17).
"""
from __future__ import annotations

import logging

from backend import api


def test_a_plugin_note_is_printed():
    """Its own handler on the tree, not a root handler (which uvicorn does
    not install and a test run does)."""
    assert set(api.LOGGED_TREES) >= {"backend", "mpa_corpus"}
    tree = logging.getLogger("mpa_corpus")
    assert any(isinstance(h, logging.StreamHandler) for h in tree.handlers)
    assert logging.getLogger("mpa_corpus.executors.remote").isEnabledFor(logging.INFO)


def test_the_level_is_a_setting(monkeypatch):
    monkeypatch.setenv("MPA_LOG_LEVEL", "debug")
    assert api._log_level() == logging.DEBUG
    monkeypatch.setenv("MPA_LOG_LEVEL", "WARNING")
    assert api._log_level() == logging.WARNING
    monkeypatch.setenv("MPA_LOG_LEVEL", "chatty")
    assert api._log_level() == logging.INFO
    monkeypatch.delenv("MPA_LOG_LEVEL")
    assert api._log_level() == logging.INFO
