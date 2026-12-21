"""The engine's `usage` port: a finished slice, split over its groups.

The engine reports a slice with its items per FILE (`mpa_corpus.usage`); the
host knows which group owns each file's project. A slice of the standard
pipeline computes for every group that inherits it, and a group's pipeline
computes the projects shared into it as well — so one slice can touch several
groups, and each gets:

  * its items, and the wall and CPU milliseconds those items' `step_results`
    hold — exact, they are per item;
  * the slice's interval, for the wall-clock time the pipeline ran for it
    (the union is taken when it is read, so a slice counts once however many
    ran beside it);
  * a share of the slice time, of the slice's own tokens and of the CPU its
    meter measured but charged to no row (`cpu_rest_ms`: a step that writes
    no `step_results` row, what any step spent after its last row) by its
    items — an allocation where a slice mixed groups, exact where it did not;
  * the tokens its items said they spent (`file_tokens`: a plugin's calls
    through the model door, and a model its service reached itself) — exact,
    each for the group of the item's own file.

CPU coverage: where the core's meter saw everything the step spent
(`metered`, a step of the core's own), every item of the slice counts as
measured, rows or remainder; a plugin's step counts the items whose rows
carry a figure, since the plugin's part is known only from them.
"""
from __future__ import annotations

import logging

from backend.data.usage import record

_log = logging.getLogger(__name__)


def split(total: int, weights: dict[int, int]) -> dict[int, int]:
    """`total` divided by `weights`, in whole numbers that add up to it
    (largest remainder)."""
    whole = sum(weights.values())
    if whole <= 0 or not weights:
        return {key: 0 for key in weights}
    exact = {key: total * w / whole for key, w in weights.items()}
    out = {key: int(value) for key, value in exact.items()}
    rest = total - sum(out.values())
    for key in sorted(exact, key=lambda k: (out[k] - exact[k], k))[:rest]:
        out[key] += 1
    return out


def groups_of_files(conn, file_ids: list[int]) -> dict[int, int]:
    """file id -> the group that owns its project (0 for none)."""
    if not file_ids:
        return {}
    marks = ",".join("?" * len(file_ids))
    rows = conn.execute(
        "SELECT f.id AS file_id, p.group_id AS group_id FROM files f"
        " JOIN projects p ON p.id = f.project_id"
        f" WHERE f.id IN ({marks})", [int(i) for i in file_ids]).fetchall()
    return {int(r["file_id"]): int(r["group_id"] or 0) for r in rows}


def by_group(conn, files: list[dict]) -> dict[int, list[int]]:
    """group -> [items, item_ms, ms_items, cpu_ms, cpu_items] over `files`."""
    owners = groups_of_files(conn, [f["file_id"] for f in files
                                    if f.get("file_id") is not None])
    out: dict[int, list[int]] = {}
    for f in files:
        group = owners.get(f.get("file_id"), 0) if f.get("file_id") else 0
        got = out.setdefault(group, [0] * 5)
        for i, name in enumerate(("items", "ms", "ms_items", "cpu_ms",
                                  "cpu_items")):
            got[i] += int(f.get(name) or 0)
    return out


def account(conn, slice_: dict) -> None:
    """Add one finished slice to the record."""
    _account_item_tokens(conn, slice_)
    groups = by_group(conn, slice_.get("files") or [])
    if not groups:
        return
    weights = {g: v[0] for g, v in groups.items()}
    started, finished = float(slice_["started"]), float(slice_["finished"])
    hour = record.hour_of(finished)
    pipeline, kind = int(slice_["pipeline_id"]), str(slice_["kind"])
    demand = bool(slice_.get("demand"))
    shares = split(max(0, int((finished - started) * 1000)), weights)
    rest = split(max(0, int(slice_.get("cpu_rest_ms") or 0)), weights)
    metered = bool(slice_.get("metered"))
    for group, (items, ms, ms_n, cpu, cpu_n) in groups.items():
        record.add_step(hour, group, pipeline, kind, demand,
                        [1, shares[group], items, ms, ms_n, cpu + rest[group],
                         items if metered else cpu_n])
        record.add_span(pipeline, group, started, finished)
    _account_tokens(slice_, weights, hour)


def _account_tokens(slice_: dict, weights: dict[int, int], hour: str) -> None:
    purpose = record.DEMAND if slice_.get("demand") else record.PIPELINE
    pipeline, kind = int(slice_["pipeline_id"]), str(slice_["kind"])
    for spent in slice_.get("tokens") or ():
        prompt = split(int(spent["prompt"]), weights)
        completion = split(int(spent["completion"]), weights)
        calls = split(int(spent["calls"]), weights)
        for group in weights:
            if not (prompt[group] or completion[group] or calls[group]):
                continue
            record.add_tokens(hour, group, purpose, kind, pipeline,
                              spent["model"], spent["service"], prompt[group],
                              completion[group], calls[group])


def _account_item_tokens(conn, slice_: dict) -> None:
    """The tokens the slice's items said they spent, each for the group of
    its own file — exact, with what was only estimated said as such. A
    service the item left empty is named from the model, as for any call."""
    spent = slice_.get("file_tokens") or []
    if not spent:
        return
    owners = groups_of_files(conn, sorted({int(t["file_id"]) for t in spent
                                           if t.get("file_id") is not None}))
    purpose = record.DEMAND if slice_.get("demand") else record.PIPELINE
    hour = record.hour_of(float(slice_.get("finished") or 0))
    for t in spent:
        file_id = t.get("file_id")
        group = owners.get(int(file_id), 0) if file_id is not None else 0
        model = str(t.get("model") or "")
        record.add_tokens(
            hour, group, purpose, str(slice_["kind"]),
            int(slice_["pipeline_id"]), model,
            str(t.get("service") or "") or record.service_of(model),
            int(t.get("prompt") or 0), int(t.get("completion") or 0),
            int(t.get("calls") or 0), int(t.get("estimated_prompt") or 0),
            int(t.get("estimated_completion") or 0))


class SlicePort:
    """`mpa_corpus.ports.Usage` for this host."""

    def slice_done(self, slice_: dict) -> None:
        from backend.data import connect
        try:
            conn = connect()
            try:
                account(conn, slice_)
            finally:
                conn.close()
        except Exception as exc:                                # noqa: BLE001
            _log.warning("slice of %s not accounted: %s",
                         slice_.get("kind"), exc)


PORT = SlicePort()
