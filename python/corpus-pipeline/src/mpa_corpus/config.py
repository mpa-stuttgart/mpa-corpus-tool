"""What the engine is told about its surroundings.

Not parameters of a step — those live in the node and go into the fingerprint —
but the facts a deployment decides: the context a model call defaults to, how
wide a step may run, and whether this process is allowed to schedule at all.
Which model the seeded graph names is a runtime setting (`settings`), not a
fact of the deployment. Where Tesseract and the layout parser sit is no longer
here: only the PDF plugin calls them, and it reads its own `MPA_TESSERACT_DIR`
and `MPA_PADDLE_PARSER_URL`.

They used to be environment variables read at import time, under the host's
prefix (now `MPA_`). A package cannot own a host's prefix, so the host reads its
environment and hands the values over with the rest of the runtime:

    runtime.configure(Runtime(..., config=EngineConfig(embed_model=...)))

Every field has the value the analysis has actually been running with, so a
host that passes nothing gets exactly today's behaviour.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EngineConfig:
    # --- Models and contexts a bare run defaults to --------------------------
    # A pipeline node carries its own model; these are what a node without one
    # uses.
    meta_num_ctx: int = 16384
    embed_model: str = "qwen3-embedding:4b"
    #: Input context per embedding request; the serving side caps the input.
    embed_num_ctx: int = 8192

    # --- Operation ------------------------------------------------------------
    #: May this process schedule work? Exactly one process in a deployment may,
    #: because open work is derived and its only lease lives in this process's
    #: memory (`backlog.claim`).
    scheduler_enabled: bool = True
    scheduler_workers: int = 1
    scheduler_cpu_slots: int = 1
    #: Slices of one step at once, for a kind that works item by item
    #: (`NodeType.item_wise`); each holds its own files (`backlog.claim`).
    #: 1 keeps one writer per fingerprint for every kind.
    scheduler_step_slices: int = 1
    #: Threads the backlog sweeps on, one step each (`backlog.start`). Each
    #: holds a connection and runs one chunk statement at a time: more buy
    #: throughput across steps, not a faster chunk.
    backlog_sweep_threads: int = 2
    scheduler_models: tuple[str, ...] = ()
    scheduler_resource_groups: tuple[tuple[str, str], ...] = ()
    #: Slices a model service (or a GPU group) takes at once, by name; one for
    #: every service not named (`scheduler._capacity`).
    scheduler_service_slices: tuple[tuple[str, int], ...] = ()
    scheduler_fairness_s: float = 0.0
    bulk_count_kinds: tuple[str, ...] = ()
    priority_file_ids: tuple[int, ...] = ()
    step_parallelism: tuple[tuple[str, int], ...] = ()
    step_batch_sizes: tuple[tuple[str, int], ...] = ()
    step_priorities: tuple[tuple[str, float], ...] = ()
    embedding_batch_size: int = 16
    embedding_prefetch: int = 1

    #: May this process RECONCILE — ask the storage providers whether the bytes
    #: behind the corpus have moved, and adopt what it finds? Rides with the
    #: scheduler flag for the same reason (adoption is a write nobody leases),
    #: but is switchable on its own, because adopting a change DROPS the
    #: derived data of the previous generation and an operator may want that
    #: off while a share is being reorganised.
    reconcile_enabled: bool = True
    #: Files examined per sweep, and the pause between sweeps. The default
    #: walks a corpus of a few hundred files in about three quarters of an hour and a
    #: 10 000-file one in about a day — a file that changes is picked up within
    #: one cycle, and nothing is asked twice in a row.
    reconcile_batch: int = 25
    reconcile_interval_s: int = 300


DEFAULT = EngineConfig()
