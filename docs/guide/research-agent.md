# The research agent

The research agent answers questions over the holdings of your current group.
It searches, reads pages, takes notes and writes an answer in which every
statement is backed by a citation. You can watch every step, steer it while it
works, and check every citation.

## Asking a question

Type a question in full sentences into the field (**Ask the inspection
reports …**) and press **Enter**. **Shift+Enter** makes a new line. There is no
send button.

| In the field | Does |
| --- | --- |
| `#` | picks a document to reference (**Cited sources** or **All documents**) |
| dragging a report from the holdings | references it (see [Searching the holdings](./search#bringing-a-document-into-the-chat)) |
| dragging marked text from a viewer or an answer | quotes it as an excerpt with file and page |
| paperclip, or Ctrl+V, or dropping a file | attaches a file to this chat (see [below](#attaching-files)) |
| microphone | dictates the question; the transcription runs in-house |

The **model** menu beside the field chooses the language model for this
research (**Model for this research**). All models run in-house. The default is
set under **Settings → Default model**.

## How an answer is built

The agent works in rounds. In each round it decides what to do next and calls a
tool. Every call stands as a row above the answer:

| Row | What the agent did |
| --- | --- |
| **Instant hits (keyword)** | a first look in the keyword index while the research carries on |
| **Search** | searched the holdings by keyword, by meaning and by visual similarity |
| **Search in file** | searched inside one document |
| **Filter files** | narrowed the holdings by facts (year, material …) |
| **Find figures** | looked for diagrams, photos and tables |
| **Read page** | read a page in full |
| **Document info** | looked up what is known about a document |
| **Save note** / **Read notes** | kept or recalled an intermediate finding |
| **Clarifying question** | asked you something (answer in the field) |

A row unfolds to show what the step turned up: its hits, with the place in the
file. **Search paths and selection** shows which search channels contributed
(keywords, meaning, image similarity) and how the final selection was made.

### Reading along

- **Reasoning** — what the model thinks between steps. Each reasoning row is
  folded at first and unfolds on its own; while the model is thinking, a small
  box shows the latest of it.
- **Researching …** — a status line says what the agent is on (**Right now**)
  and what comes next (**Next**).
- **How near the answer is** — the top of the status card shows a three-part
  bar with **This will take a while**, **Well under way** or **Almost done**,
  and why (round 3, the model is being loaded, the answer is being written …).
  It is a stage, not a clock: the interface never shows durations.
- **Progress ledger** — after each round the ledger says whether the research
  is moving forward. A round that found no new source counts as standing still
  without asking a model; a round with new sources is judged by a model. If the
  research stands still for two rounds, the agent is told to re-plan; after
  four, it is made to answer.
- **History condensed** — in a long research the older rounds are condensed
  into a summary of the state so far, so that the model's context window does
  not overflow. The row shows the summary the model sees.

The answer appears once it is one — not word by word from the first token — and
then reveals itself at a calm reading pace. **Jump to latest** brings you back
to the end if you scrolled away.

## Citations and sources

Citations stand in the answer as numbers. The left column switches to
**Sources of this answer**: one entry per document, and under it the places
cited from it (folded behind a counter). Documents you attached to the
question are marked **attached**. Every cited document names its project.

- A **number in the text** opens the cited place in the **File** column — the
  page or figure, not the start of the document — and highlights the
  **sentence** the statement rests on. Where no sentence can be found, the
  search words are highlighted instead.
- A **row in the sources** opens the same way.
- **Holdings** (the other tab) brings back the full list.

If a cited file was re-read after the answer, its source is marked **File
changed since**: what is at the cited place may no longer be what was quoted.

## Verification

After every answer, a second model that did not write it checks each citing
sentence against the text of the cited page. The row **Citations checked**
counts the verdicts, and the citation numbers carry a mark:

| Verdict | Meaning |
| --- | --- |
| **supported** | the page says what the sentence claims |
| **partly supported** | the page backs part of it |
| **not supported** | the page does not say it |
| **unchecked** | could not be checked — e.g. a figure rather than text, no text in the holdings, or the time budget ran out; never counted as supported |

Unfold the row to read each checked sentence with its verdict and what **The
page says**.

Before the model is asked, every number in a sentence is looked up in the text
of the cited page, with its unit. A number the page does not carry makes the
sentence **not supported** at once, with the reason **value not in the cited
part**. A decimal comma counts the same as a point, and a range may be written
with a dash, "bis" or "to"; a page or table number ("S. 4", "Tabelle 3"), the
report's own number and a designation the page carries as written (1.4301,
EN ISO 6892-1) are not looked up as values. When every number is found, the
model still decides: finding the numbers never makes a sentence supported.

A sentence found **not supported** is corrected where it stands: the answer
stays on screen while a short call rewrites that sentence against the page
(**correcting one sentence …**). The row **Answer corrected** lists what was
changed; a sentence that cannot be backed at all is **struck**. Only the
corrected sentences are checked again.

## Formulas

Answers render mathematical notation (`$…$`, `$$…$$`, `\(…\)`, `\[…\]`) as
formulas. Copying an answer, quoting a passage or dragging it carries the TeX
source rather than the rendered characters.

## Steering a running research

While the agent works, the field becomes **Interject: correct the course while
it researches …**. Type a correction or a hint and press Enter; the agent reads
it before its next step (it shows up as an **Interjection** row).

| Button | Effect |
| --- | --- |
| **Answer now** | the agent stops searching and writes the answer from what it has (no correction round follows) |
| **Abort** | stops the research immediately |

## After the answer

Under an answer: **Copy**, **Retry**, **New chat from here**. Your own question
can be edited (**Edit**) and sent again; **Previous version** / **Next version**
switch between the answers. A follow-up question continues the same
conversation.

The indicator **Local model's context window {pct}% full** shows how much of
the model's window the conversation uses, split into instructions, tool
descriptions, dialog and tool results.

## Attaching files

The paperclip (or Ctrl+V, or dropping a file onto the field) uploads a PDF,
Word, PowerPoint, Excel, text or Markdown file or an image — every kind of file
the installation can analyse. The file:

- belongs to **this chat** and to you: it is stored privately, not in any
  project, and nobody else can open it;
- is referenced with `#` in your question;
- is analysed only as far as the agent needs — until then, the agent is told it
  has not been analysed yet and can request the analysis it needs.

A text file of a kind nothing analyses (a `.log`, `.json` or `.csv`, or a
`.txt` where the installation has no plain-text plugin) is not stored; its text
is inserted as a quote.

## History

Signed in, every research is kept. **History** in the rail lists the chats of
the current group; search them by question or answer, click to reopen, or
delete them. A reopened chat shows its steps, hits, swarm and verification as
they were, and can be continued.

## Tips

- Ask for what you need, not for keywords: "Which standard governed the tensile
  tests on aluminium alloys in 2012?" works better than "tensile aluminium 2012".
- Reference the report you mean with `#` or by dragging it in.
- If the research drifts, interject rather than starting over.
- For broad questions with several independent parts, switch on
  [research with subagents](./swarm-research).
