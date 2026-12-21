"""Domains: separate analyses of separate holdings in one installation.

A pipeline may belong to a DOMAIN (`pipelines.domain`). A domain has a data
state of its own — its primary pipeline, its adopted run, its analysis levels
— and its pipelines analyse only the projects the domain holds. The host says
what a domain is and which projects it holds (`Runtime.domain_scope`); the engine knows a
domain only as a number. The host's domains are its access groups
(2026-10-15: "the groups should be able to modify the analysis pipelines, as
their content might differ drastically").

The domain `None` is the installation's own: the unsuffixed settings
(`active_pipeline_id`, `active_run_id`, `aspect_levels`) are its, and its
pipelines analyse what the scope says for `None` — everything, until a host
says otherwise. An engine without a host, and every database from before
domains, has exactly this one.

The scope comes in two halves, because a file is analysed by several domains
when its project is shared into them but is LIVE in only one: `own` are the
projects a domain holds, whose live projection (the columns on `files`, the
unclaimed rows) its adopted run writes; `analysed` adds the projects shared
into it, which its pipelines compute for its own data state and nothing else.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

#: The installation's own domain.
INSTALLATION = None


@dataclass(frozen=True)
class Scope:
    """Which projects a domain holds (`own`) and analyses (`analysed`, a
    superset), each as a subquery yielding project ids with its parameters —
    SQL rather than a list, so it reads the projects as they are at the moment
    a query runs. None in a field means every project."""
    own: tuple[str, tuple] | None
    analysed: tuple[str, tuple] | None


EVERYTHING = Scope(None, None)

def scope(domain: int | None) -> Scope:
    """What a domain holds, as the host says (`Runtime.domain_scope`)."""
    from mpa_corpus import runtime
    rt = runtime.current() if runtime.configured() else None
    fn = getattr(rt, "domain_scope", None)
    return EVERYTHING if fn is None else fn(domain)


def setting_key(name: str, domain: int | None) -> str:
    """The `app_settings` key of a per-domain setting."""
    return name if domain is None else f"{name}@{int(domain)}"


def of_pipeline(conn, pipeline_id: int | str | None) -> int | None:
    """The domain a pipeline belongs to; None for an unknown id."""
    if pipeline_id in (None, "", 0):
        return None
    try:
        row = conn.execute("SELECT domain FROM pipelines WHERE id = ?",
                           (int(pipeline_id),)).fetchone()
    except (TypeError, ValueError):
        return None
    if row is None or row["domain"] is None:
        return None
    return int(row["domain"])


def of_graph(pipeline: dict | None) -> int | None:
    """The domain of a pipeline dict — a head or a run's graph."""
    value = (pipeline or {}).get("domain")
    return None if value is None else int(value)


def known(conn) -> list[int | None]:
    """Every domain some pipeline belongs to, the installation's first."""
    rows = conn.execute(
        "SELECT DISTINCT domain FROM pipelines WHERE domain IS NOT NULL"
        " ORDER BY domain").fetchall()
    return [None, *(int(r["domain"]) for r in rows)]


def _in(held: tuple[str, tuple], alias: str, file_column: str
        ) -> tuple[str, list]:
    target = f"{alias}.id" if not file_column else f"{alias}.{file_column}"
    subquery, params = held
    return (f" AND EXISTS (SELECT 1 FROM files df WHERE df.id = {target}"
            f" AND df.project_id IN ({subquery}))", list(params))


def analysed_sql(pipeline: dict | None, alias: str, file_column: str = ""
                 ) -> tuple[str, list]:
    """The clause keeping a pipeline's work to the projects its domain
    analyses (`work._aspect_clause`); empty where that is every project."""
    held = scope(of_graph(pipeline)).analysed
    return ("", []) if held is None else _in(held, alias, file_column)


def own_sql(pipeline: dict | None, alias: str, file_column: str = ""
            ) -> tuple[str, list]:
    """The clause keeping the LIVE writes of a pipeline to the projects its
    domain holds; empty where that is every project."""
    held = scope(of_graph(pipeline)).own
    return ("", []) if held is None else _in(held, alias, file_column)


def own_condition(pipeline: dict | None, alias: str) -> tuple[str, list]:
    """`own_sql` as a bare condition over `files {alias}`, true where every
    project is held."""
    held = scope(of_graph(pipeline)).own
    if held is None:
        return "1 = 1", []
    subquery, params = held
    return f"{alias}.project_id IN ({subquery})", list(params)


def owns_file(conn, pipeline: dict | None, file_id: int) -> bool:
    """Whether a file is live in the pipeline's domain."""
    held = scope(of_graph(pipeline)).own
    if held is None:
        return True
    subquery, params = held
    return conn.execute(
        f"SELECT 1 FROM files WHERE id = ? AND project_id IN ({subquery})",
        (int(file_id), *params)).fetchone() is not None


__all__ = ["EVERYTHING", "INSTALLATION", "Scope", "analysed_sql", "known",
           "of_graph", "of_pipeline", "own_condition", "own_sql", "owns_file", "scope",
           "setting_key"]
