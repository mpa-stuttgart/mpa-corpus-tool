"""Backend selection of the search -- the ONLY place that inspects the active
DB backend. The search ladder (shared.run_ladder) receives the result as a
parameter; no backend branch spreads across the rest of the search code.
"""
from __future__ import annotations


def get_adapter():
    """Adapter module of the active DB backend ('sqlite' | 'postgres').
    Imported lazily so no cycle shared <-> adapters arises."""
    from backend.data import store
    if store.backend_name() == "postgres":
        from .adapters import postgres as adapter
    else:
        from .adapters import sqlite as adapter
    return adapter
