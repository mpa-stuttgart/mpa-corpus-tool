"""The engine's command-line entry points, with this deployment behind them.

`mpa_corpus` reaches its database, blobs and models through ports and is told
about them once (python/app/backend/services/corpus). The server does that in
its lifespan; a command-line entry point has no host, so it runs through here:

    python tools/corpus_cli.py ingest                index every blob

There were three more — `vlm`, `metadata` and `ocr` — and they were each a
second implementation of a step the graph already has. They wrote where the
pipeline does not: page text with no step key, metadata with no step key, and a
searchable PDF into a column of its own. Results without a step key are
invisible to every pipeline, count towards nothing, and are not re-derivable —
and the columns they filled were the last reason those columns existed. What
they did is a node now, scheduled, with its results under the step's
fingerprint; re-running one is `recompute` on that step.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python" / "app"))

COMMANDS = {
    "ingest": "mpa_corpus.executors.ingest",
}


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        print("commands: " + ", ".join(sorted(COMMANDS)))
        return 2
    import importlib

    from backend.services import corpus

    corpus.configure()
    module = importlib.import_module(COMMANDS[sys.argv[1]])
    sys.argv = [f"{sys.argv[0]} {sys.argv[1]}"] + sys.argv[2:]
    module.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
