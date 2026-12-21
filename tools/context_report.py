"""What a research turn cost in context, round by round.

    uv run python tools/context_report.py --thread <thread_id>
    uv run python tools/context_report.py --chat <chat_id>

**Why this exists.** On 2026-09-26 a swarm's synthesis round was refused by
the engine — 59,537 prompt tokens where the estimate saw 37,000 — and the
only figures anybody had were in the log. Since then every round records
what it planned with and what the runner counted (`graph._agent_round`,
trace entry `round`), and every compaction records what it did and what it
saved (trace entry `compact`, the stand or the stubs). This prints them,
so a before/after of a change to the compaction is a number and not a
feeling.

`--thread` reads the graph's checkpoint (the live thread of a research, the
authoritative record). `--chat` reads a stored chat's step rows — a stored
chat keeps no derivation, only the timeline the page drew, so it shows the
compaction rows and nothing per round.

Columns per round: the runner's own prompt count (`prompt`), the engine's
count the round planned with (`counted`, `-` where there was no tokenize
door), the anchored estimate (`estimate`), the output, the output budget
the round went out with and the window. A compaction is a line of its own,
between the rounds it stood between.
"""
from __future__ import annotations

import argparse
import json
import sys


def _fmt(value) -> str:
    return "-" if value is None else f"{int(value):,}".replace(",", ".")


def _thread_rows(thread_id: str) -> list[dict]:
    from backend.services.agentgraph.graph import get_graph

    state = get_graph().get_state({"configurable": {"thread_id": thread_id}})
    values = state.values or {}
    if not values:
        raise SystemExit(f"no checkpoint for thread {thread_id!r}")
    return [e for e in (values.get("trace") or [])
            if e.get("kind") in ("round", "compact")]


def _chat_rows(chat_id: str) -> list[dict]:
    from backend.data import connect

    conn = connect()
    try:
        rows = conn.execute(
            "SELECT steps FROM chat_messages WHERE chat_id = ? ORDER BY created_at",
            (chat_id,)).fetchall()
    finally:
        conn.close()
    if not rows:
        raise SystemExit(f"no messages for chat {chat_id!r}")
    out: list[dict] = []
    for row in rows:
        raw = row["steps"] if "steps" in row.keys() else row[0]
        try:
            steps = json.loads(raw) if isinstance(raw, str) else (raw or [])
        except json.JSONDecodeError:
            continue
        for step in steps or []:
            if step.get("kind") == "compact":
                out.append({"kind": "compact", "mode": step.get("mode"),
                            "count": step.get("count"),
                            "through_round": step.get("through_round"),
                            "model": step.get("model"), "ms": step.get("ms"),
                            "before_tokens": step.get("before_tokens"),
                            "after_tokens": step.get("after_tokens")})
    return out


def report(rows: list[dict]) -> str:
    lines = [f"{'round':>5}  {'prompt':>8}  {'counted':>8}  {'estimate':>8}"
             f"  {'output':>7}  {'predict':>7}  {'window':>7}  model"]
    for e in rows:
        if e.get("kind") == "round":
            lines.append(f"{e.get('round', '-'):>5}  {_fmt(e.get('prompt')):>8}"
                         f"  {_fmt(e.get('counted')):>8}  {_fmt(e.get('estimate')):>8}"
                         f"  {_fmt(e.get('output')):>7}  {_fmt(e.get('predict')):>7}"
                         f"  {_fmt(e.get('window')):>7}  {e.get('model') or ''}")
        else:
            what = ("stand" if e.get("mode") == "stand" else "stub")
            detail = (f"rounds 1-{e.get('through_round')} -> stand by {e.get('model')}"
                      f" in {_fmt(e.get('ms'))} ms" if what == "stand"
                      else f"{e.get('count')} tool results stubbed")
            lines.append(f"{'':>5}  compact ({what}): {detail};"
                         f" {_fmt(e.get('before_tokens'))} -> {_fmt(e.get('after_tokens'))}"
                         " tokens")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--thread", help="a live thread id (the checkpoint)")
    group.add_argument("--chat", help="a stored chat id (its timeline rows)")
    args = ap.parse_args(argv)
    rows = _thread_rows(args.thread) if args.thread else _chat_rows(args.chat)
    if not rows:
        print("nothing recorded")
        return 0
    print(report(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
