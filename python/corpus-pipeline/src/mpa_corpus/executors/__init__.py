"""One executor per node kind — thin on purpose.

The work itself is here: rendering, OCR, prompts, detection geometry, the
document graph. What is NOT here is the bookkeeping — which items are open,
which version of the upstream text to read, under which key to write. That is
`runner`, and keeping the two apart is what lets a step be added without
touching the scheduler.
"""
