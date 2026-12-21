# Introduction

MPA-Corpus is a research assistant over a holdings of documents — test
reports, expert opinions, letters, drawings, spreadsheets, presentations,
photographs. You ask a question in plain language; a research agent searches
the holdings, reads the relevant pages and writes an answer in which every
statement carries a citation down to the page. A click on a citation opens the
document at that page and highlights the sentence the statement rests on.

The tool was built at the MPA for its archive of test reports, but nothing in
it is specific to test reports: what a holdings contains, which facts are
extracted from it and how the agent is instructed are configured per group.

## What it does

| You want to … | The tool … |
| --- | --- |
| Find documents | searches keywords and meaning over the published text, with filters on the facts the analysis extracted (year, customer, material, standard …). |
| Get an answer | lets a research agent search, read and cite; you can follow every step it takes. |
| Trust the answer | checks every cited sentence against its page with a second model and marks it supported, partly supported or not supported; unsupported sentences are corrected in place. |
| Research broadly | with subagents switched on, splits a question into directions itself and sends a swarm of subagents, one per direction, then merges their results. |
| Work with your own files | lets you upload files into projects, or attach a document to a single chat. |

## Answers you can check

An answer without evidence is worthless for a testing institute. That is why
the tool is built around citations:

- Citations are **page-exact**: a file and a place in it, not just a document.
- A number in the answer opens **the cited passage**, not the start of the file.
- The **sentence** that carries the claim is highlighted on the page.
- A **verification** step reads each citing sentence against its page and says
  whether the page supports it.

## Fully on-premise

All language models, embedding models, OCR and vision models run on inference
services inside your organisation. Nothing is sent to an external model or a
web search: the tool refuses external model endpoints, and there is no web
search to switch on. Uploaded files and the holdings stay on your servers.

## Who sees what

Documents are organised in **projects**, and projects belong to **groups**. You
read and research in one group at a time and see its projects plus those shared
into it. A research in one group never draws on another group's projects. See
[Projects and groups](./projects).

## How this guide is organised

| Page | For | Covers |
| --- | --- | --- |
| [Getting started](./getting-started) | everyone | signing in, the first screen, the layout, groups, language |
| [Searching the holdings](./search) | everyone | the holdings column, the query language, filters, sorting, opening documents |
| [The research agent](./research-agent) | everyone | asking, following the research, citations, verification, steering |
| [Research with subagents](./swarm-research) | everyone | the subagents switch, watching the workers, the board, merging |
| [Projects and groups](./projects) | members and group admins | projects, sharing, the file tree, uploads, analysis scope |
| [Administration](./administration) | group admins and global admins | members, pipelines, prompts, users, sign-in, model tags, comparison lab |

::: tip Guided tours
The tool explains itself as well. The question mark at the bottom of the left
rail opens **Help** with guided tours for every surface; they also start on
their own the first time you reach a surface (switch this off under
**Settings → Show tours on a first visit**).
:::

Developers will find the architecture in the [core platform](../develop/)
section and the plugin contract under [plugin development](../plugins/).
