"""What a group uses (2026-12-16): storage, model tokens, pipeline time.

Four records, each kept where it is cheapest to keep it:

  * `record` — model tokens and pipeline slices, gathered in memory where they
    happen (`spent` beside every place a model answer carries a count, the
    engine's `usage` port for a finished slice) and added to the database by a
    flusher thread in hourly buckets (`usage_tokens`, `usage_steps`) and as
    intervals (`usage_spans`). A model call is never held up, and never fails,
    because the accounting did.
  * `storage` — what a group holds, counted by a snapshot in the background
    (daily, or when somebody asks) into `usage_storage`. The page reads the
    last snapshot; nobody waits for a scan.
  * `report` — the figures a page shows, read from those tables only.

Attribution: a file belongs to the group that owns its project
(`projects.group_id`), also where the project is shared into another group;
a slice over files of several groups is split by their items; a call made for
a research turn belongs to the group the turn reads in. Group 0 is no group:
the chat uploads, and a call no turn and no slice made.
"""
