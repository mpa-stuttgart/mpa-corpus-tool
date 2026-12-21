"""The figures a usage page shows, read from the usage tables only.

Nothing here scans the corpus: storage is the last snapshot, tokens and step
figures are hourly sums, and the wall-clock time is the union of a few
intervals. A period is `[start, end)` in epoch seconds; an hourly row counts
when its hour overlaps the period, intervals are clipped to it exactly.
"""
from __future__ import annotations

import time
from collections import defaultdict

from backend.data.usage import record, storage
from backend.data.usage.flush import merged

_DAY_S = 86400


def iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _hours(start: float, end: float) -> tuple[str, str]:
    """The hour keys a period covers, `[first, after)`."""
    return record.hour_of(start), record.hour_of(end + 3599)


def _union_ms(intervals, start: float, end: float) -> int:
    clipped = [(max(a, start), min(b, end)) for a, b in intervals]
    return int(sum(b - a for a, b in merged(clipped) if b > a) * 1000)


def _days(intervals, start: float, end: float) -> list[dict]:
    """The union per UTC day — when the pipeline ran, day by day."""
    out = []
    day = start - start % _DAY_S
    while day < end:
        ms = _union_ms(intervals, max(day, start), min(day + _DAY_S, end))
        out.append({"day": time.strftime("%Y-%m-%d", time.gmtime(day)),
                    "wall_ms": ms})
        day += _DAY_S
    return out


def _spans(conn, start: float, end: float, group: int | None) -> list:
    where, params = "finished_at > ? AND started_at < ?", [start, end]
    if group is not None:
        where += " AND group_id = ?"
        params.append(int(group))
    return conn.execute(
        "SELECT pipeline_id, group_id, started_at, finished_at FROM usage_spans"
        f" WHERE {where}", params).fetchall()


def _names(conn, table: str, ids) -> dict[int, str]:
    ids = sorted({int(i) for i in ids if i})
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT id, name FROM {table} WHERE id IN ({marks})",
                        ids).fetchall()
    return {int(r["id"]): r["name"] for r in rows}


def wall_clock(conn, start: float, end: float, group: int | None) -> dict:
    """When the pipeline ran: in all, per pipeline, per day."""
    rows = _spans(conn, start, end, group)
    every = [(float(r["started_at"]), float(r["finished_at"])) for r in rows]
    by_pipeline: dict[int, list] = defaultdict(list)
    for r in rows:
        by_pipeline[int(r["pipeline_id"])].append(
            (float(r["started_at"]), float(r["finished_at"])))
    names = _names(conn, "pipelines", by_pipeline)
    return {"wall_ms": _union_ms(every, start, end),
            "days": _days(every, start, end),
            "pipelines": sorted(
                ({"pipeline_id": pid, "name": names.get(pid, ""),
                  "wall_ms": _union_ms(spans, start, end)}
                 for pid, spans in by_pipeline.items()),
                key=lambda p: -p["wall_ms"])}


_STEP_SUMS = ("slices", "slice_ms", "items", "item_ms", "ms_items", "cpu_ms",
              "cpu_items")


def steps(conn, start: float, end: float, group: int | None) -> list[dict]:
    """Per step kind: slices, slice time, items, and their measured time."""
    first, after = _hours(start, end)
    where, params = "hour >= ? AND hour < ?", [first, after]
    if group is not None:
        where += " AND group_id = ?"
        params.append(int(group))
    sums = ", ".join(f"SUM({c}) AS {c}" for c in _STEP_SUMS)
    rows = conn.execute(
        f"SELECT kind, demand, {sums} FROM usage_steps WHERE {where}"
        " GROUP BY kind, demand ORDER BY SUM(slice_ms) DESC", params).fetchall()
    return [{"kind": r["kind"], "demand": bool(r["demand"]),
             **{c: int(r[c] or 0) for c in _STEP_SUMS}} for r in rows]


def tokens(conn, start: float, end: float, group: int | None) -> list[dict]:
    """Tokens by purpose, step and model."""
    first, after = _hours(start, end)
    where, params = "hour >= ? AND hour < ?", [first, after]
    if group is not None:
        where += " AND group_id = ?"
        params.append(int(group))
    rows = conn.execute(
        "SELECT purpose, detail, model, MAX(service) AS service,"
        " SUM(prompt_tokens) AS prompt, SUM(completion_tokens) AS completion,"
        " SUM(calls) AS calls, SUM(estimated_prompt_tokens) AS est_prompt,"
        " SUM(estimated_completion_tokens) AS est_completion"
        f" FROM usage_tokens WHERE {where}"
        " GROUP BY purpose, detail, model", params).fetchall()
    out = [{"purpose": r["purpose"], "detail": r["detail"],
            "model": r["model"], "service": r["service"] or "",
            "prompt": int(r["prompt"] or 0),
            "completion": int(r["completion"] or 0),
            "calls": int(r["calls"] or 0),
            # Of `prompt`/`completion`, how many are an estimate.
            "estimated_prompt": int(r["est_prompt"] or 0),
            "estimated_completion": int(r["est_completion"] or 0)}
           for r in rows]
    return sorted(out, key=lambda t: -(t["prompt"] + t["completion"]))


def stored(conn) -> dict:
    """The last snapshot: group -> kind -> {bytes, rows}."""
    taken = storage.latest(conn)
    out: dict[int, dict] = defaultdict(dict)
    if taken:
        for r in conn.execute("SELECT group_id, kind, bytes, rows FROM"
                              " usage_storage WHERE taken_at = ?", (taken,)):
            out[int(r["group_id"])][r["kind"]] = {
                "bytes": int(r["bytes"]), "rows": int(r["rows"])}
    return {"taken_at": taken, "groups": dict(out)}


#: Index -> the kinds whose rows it indexes (its estimate goes by them).
_INDEXED = {"index_text": ("item_text",),
            "index_vectors": ("vectors", "visual_vectors")}


def index_estimate(snap: dict, group: int) -> dict:
    """A group's share of each shared index, by its rows."""
    groups = snap["groups"]
    whole = groups.get(storage.INSTALLATION, {})
    out = {}
    for index, kinds in _INDEXED.items():
        size = (whole.get(index) or {}).get("bytes")
        if size is None:
            continue
        all_rows = sum((g.get(k) or {}).get("rows", 0) for gid, g in
                       groups.items() if gid != storage.INSTALLATION
                       for k in kinds)
        own = sum((groups.get(group, {}).get(k) or {}).get("rows", 0)
                  for k in kinds)
        share = own / all_rows if all_rows else 0.0
        out[index] = {"bytes": int(size * share), "share": round(share, 4)}
    return out


def _storage_of(snap: dict, group: int) -> dict:
    return {"taken_at": snap["taken_at"],
            "kinds": snap["groups"].get(group, {}),
            "index_estimate": index_estimate(snap, group),
            **storage.state()}


def group_report(conn, group: int, start: float, end: float) -> dict:
    """One group's figures for `[start, end)`."""
    return {"period": {"from": iso(start), "to": iso(end)},
            "group": {"id": int(group),
                      "name": _names(conn, "access_groups", [group]).get(
                          int(group), "")},
            "storage": _storage_of(stored(conn), int(group)),
            "tokens": tokens(conn, start, end, group),
            "pipeline": {**wall_clock(conn, start, end, group),
                         "steps": steps(conn, start, end, group)}}


def _per_group(conn, start: float, end: float) -> dict[int, dict]:
    """group -> tokens, step sums and wall-clock time in the period."""
    first, after = _hours(start, end)
    out: dict[int, dict] = defaultdict(_empty)
    for r in conn.execute(
            "SELECT group_id, SUM(prompt_tokens) AS p, SUM(completion_tokens)"
            " AS c, SUM(calls) AS n, SUM(estimated_prompt_tokens)"
            " + SUM(estimated_completion_tokens) AS e FROM usage_tokens"
            " WHERE hour >= ? AND hour < ? GROUP BY group_id", (first, after)):
        got = out[int(r["group_id"])]
        got.update(prompt=int(r["p"] or 0), completion=int(r["c"] or 0),
                   calls=int(r["n"] or 0), estimated=int(r["e"] or 0))
    sums = ", ".join(f"SUM({c}) AS {c}" for c in _STEP_SUMS)
    for r in conn.execute(f"SELECT group_id, {sums} FROM usage_steps WHERE"
                          " hour >= ? AND hour < ? GROUP BY group_id",
                          (first, after)):
        out[int(r["group_id"])].update({c: int(r[c] or 0) for c in _STEP_SUMS})
    spans: dict[int, list] = defaultdict(list)
    for r in _spans(conn, start, end, None):
        spans[int(r["group_id"])].append((float(r["started_at"]),
                                          float(r["finished_at"])))
    for group, intervals in spans.items():
        out[group]["wall_ms"] = _union_ms(intervals, start, end)
    return out


def installation_report(conn, start: float, end: float) -> dict:
    """Every group side by side, the chat uploads (group 0) as a row of
    their own, and what belongs to no group."""
    snap = stored(conn)
    figures = _per_group(conn, start, end)
    named = {int(r["id"]): r["name"] for r in
             conn.execute("SELECT id, name FROM access_groups ORDER BY name")}
    rows = [{"id": gid, "name": name, **figures.get(gid, _empty()),
             "storage": snap["groups"].get(gid, {}),
             "index_estimate": index_estimate(snap, gid)}
            for gid, name in named.items()]
    uploads = {"id": 0, "name": "", **figures.get(0, _empty()),
               "storage": snap["groups"].get(0, {}),
               "index_estimate": index_estimate(snap, 0)}
    return {"period": {"from": iso(start), "to": iso(end)},
            "groups": rows, "uploads": uploads,
            "installation": {
                "storage": {"taken_at": snap["taken_at"],
                            "kinds": snap["groups"].get(storage.INSTALLATION,
                                                        {}),
                            **storage.state()},
                "tokens": tokens(conn, start, end, None),
                "pipeline": {**wall_clock(conn, start, end, None),
                             "steps": steps(conn, start, end, None)}}}


def _empty() -> dict:
    return {"prompt": 0, "completion": 0, "calls": 0, "estimated": 0,
            "wall_ms": 0,
            **{c: 0 for c in _STEP_SUMS}}
