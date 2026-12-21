# What a group uses

Group admins see what their group uses on the group page, tab **Usage**. Global
admins see every group side by side under **Users and groups → Usage**.

A project always counts for the group that **owns** it. A project shared into
your group from another counts there, not with you; a project of yours that you
share with others still counts with you.

## The period

At the top: **24 hours**, **7 days**, **30 days** or **Custom period** with two
dates (both days count whole). Model use and pipeline time are those of the
period; storage is always the latest count.

## Storage

- **Originals on the platform**: the files the platform keeps itself, uploaded
  or imported — their size and how many.
- **Originals at a directory agent**: files a directory agent keeps on its own
  machine. The platform fetches them only to analyse them; they take no space
  here, but they are your holdings.
- **Derived**: what the analysis made from the files, kind by kind — items,
  element texts, file texts, readings, vectors, image vectors, attributes, field
  values, renditions (such as the searchable copy of a scan) and stored crops,
  each with its rows and its size.
- **Share of shared indexes**: the search indexes are shared by every group. The
  share shown is an **estimate** by the number of your rows (marked ≈).

Storage is counted in the background, once a day. The line above says when it
was counted last; the arrow beside it counts again now. Counting a large
installation takes a while; the page fills in when it is done.

## Models

Tokens the models read (**Prompt**) and wrote (**Completion**), and how many
calls, listed by **Purpose** and by **Model**. The purposes are the pipeline's
steps (by step, such as „Pipeline: vision.describe“), requests for analysis, the
research (lead agent, subagents, stand, evidence check, correction, progress
ledger, narrator, status line), the direct comparison (everything its columns
spent, by what it was for, such as „Comparison: Subagent“), the evidence
sentence of a citation, the search
(query embedding and reranking) and images in the chat. Everything is counted
per call; what a plugin spent counts for the group whose page it was, and only
where one of the core's own steps worked for several groups at once are its
tokens split between them by the number of items. A count marked **≈** includes
estimates: a model that a plugin's own service reaches (the layout parser's
PaddleOCR-VL) reports no tokens, so they are estimated from the image size and
the length of the answer; the tooltip says how many.

## Pipeline

- **Running time**: how long the pipeline was running for your group in real
  time. Work running side by side counts once.
- **Slice time**: the time of all work together. When the pipeline works on
  several things at once, it is larger than the running time.
- **Items**: how many items the pipeline worked on.
- **CPU**: processor time. The pipeline's own steps are measured whole; a
  plugin's step only where the plugin reports it. The line below says for how
  many items it was measured.

Below that the running time per pipeline and per day, and a table per step:
items, slices, slice time, time per item and CPU time.

Not counted for any group: the work that keeps the pipeline going (scheduling,
working out what is open), the database's own housekeeping and the graphics
processors. There is no figure for GPU time.
