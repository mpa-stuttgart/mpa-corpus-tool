# Search and retrieval

Search serves two clients: people (the search box and filters in the holdings view,
`GET /api/search`) and the research agent (its `search` and `search_document` tools). Both read
the same projection of the same data state, through the same masking by group and project.
What the agent additionally gets is **hybrid retrieval**: a keyword arm and one vector arm per
channel the pipeline declares, fused, then reranked by a cross-encoder.

## Overview

```text
 query
   |
   +--> keyword ladder (FTS)          bm25 over item_text of passage-level items
   +--> keyword:<type> arms           FTS over types reported upward (deep readings)
   +--> items:<type> vector arms      one per vector channel the graph declares
   +--> visual arm                    page / crop image vectors, if declared
   |
   v
 RRF fusion by address and signal family (k = 60)  ->  pool (e.g. 30, each arm's best kept)
   |
   v
 cross-encoder rerank (the pipeline's, else the house default)  ->  top hits for the agent
```

The modes are a pipeline parameter (`pipelines.retrieval`): `hybrid` (default), `bm25` or
`dense`. If the vector side fails — cold embedding model, no vectors yet — retrieval falls back
to the keyword ladder and says so in its hints; research does not fail on it.

## The keyword ladder

The full-text search is written once, backend-neutrally, in `backend/data/search/shared.py`
(`run_ladder`), and calls backend-specific primitives through an adapter:

| Backend | Adapter | Engine |
|---|---|---|
| SQLite | `search/adapters/sqlite.py` | FTS5 (`MATCH`, `bm25()`, `snippet()`), `unicode61 remove_diacritics 2` |
| Postgres | `search/adapters/postgres.py` | Tiger Data's `pg_textsearch` (BM25 `<@>`), `tsquery` filter, `ts_headline`, vocabulary `item_terms` ([below](#the-postgres-index)) |

The ladder: stopwords out → filename and order-number step → either the wildcard path (if the
query contains `*`) or exact → language variants with AND → variants with OR. The variant step
always runs, because synonyms and spelling variants coexist in a real corpus and searching one
spelling would otherwise return only its subset. Each rung is recorded in a trace that drives
the search explanation in the UI.

**A query is spelled like the store.** `run_ladder`, `search_pages`,
`search_hybrid` and `embed_query` spell the query (and the excluded terms) with
`mpa_corpus.spelling.spell` before anything else. It is the same function the
stored text was spelled with ([data model](data-model.md#one-spelling)), so a
pasted `∆K` finds the `ΔK` the store holds, and a `µm` typed with AltGr+M finds
the `μm`. The claim of an evidence lookup, the numbers and units of the value
check, and the vocabulary fold (`vocabulary.fold`) are spelled the same way.

The ladder searches **passage-level** items only (`content.is_passage`): pages, slides,
sections — not crops or passages below them. Rows whose `item_text.indexed` is false are not in
the index; whether a row is in the FTS is known by the row.

### The Postgres index

Postgres searches with `pg_textsearch` (PostgreSQL licence), built into the database image
(`deploy/Dockerfile.postgres`); until 2026-12-16 it was ParadeDB's `pg_search`, which is AGPL.
`backend/data/store/pg_fulltext.py` lays everything on every start, as the schema is:

- `item_text_bm25`, a BM25 index over `translate(text, '/', ' ')` of the rows with
  `indexed = 1` — the rows FTS5's `items_fts` holds. The slash goes because Postgres's parser
  reads `12.5/13.5` as a number and a path `/13.5`; FTS5 splits there.
- the text search configuration `mpa_search`: `simple` (lowercase, no stemming, no stopwords)
  with contrib `unaccent` in front, so the index holds `schweissnahte` for "Schweißnähte" the
  way unicode61 holds `schweißnahte`. Unlike FTS5 it also spells ß as ss, so "Riß" and "Riss"
  are one word. Every query names the configuration itself.
- `item_terms`, every indexed word once (a row trigger adds, nothing removes): what `fts5vocab`
  is to SQLite — typo correction (`pg_trgm`, then one edit at most), infix wildcards, and the
  words a prefix stands for.

A rung is a `tsquery` (`adapters/pg_query.py`). `<@>` scores words and knows no prefix, and its
ordered index walk (top-k, Block-Max WAND) is fast only while nothing else filters, so
`adapters/pg_vocabulary.py` plans each rung: a prefix goes into the ranked words as every
indexed word it stands for (at most 1,000, then the shortest, in the filter too), the words as
typed count three times, and the `tsquery` is checked on the rows the walk yields. Where a
match must satisfy several parts, the part held by the fewest rows (below 2,000) drives: only
its rows are tokenised. A sort other than relevance enumerates every match along the same walk.
The snippet is `ts_headline` with the same `>>`/`<<` marks as FTS5's `snippet()`.

Measured against FTS5 on the same pages (42 queries, words, compounds, identifiers, AND
queries): the match counts are equal except where ß became ss; the top 10 overlap 0.68 on
average (median 0.8), the top 20 0.74 (0.8). Most of the rest is ranking within near ties: FTS5
scores a prefix as one term, BM25 here sums the words it stands for. A query takes about 7 ms
(median) and at most some 30 ms on ten thousand pages; a sort other than relevance over
thousands of matches takes a second or more, since it tokenises every match.

### Search rings

The variant step expands each term with its spelling variants (ue/ü, ss/ß, the folded form) and
with **search rings**: sets of interchangeable spellings of the same thing
(`backend/data/search/rings.py`, table `search_rings`). A `synonym` ring holds a technical term
in its languages and abbreviations; a `material` ring holds one material under its standards and
countries and is compared without spaces and separators. Each member has a role: `both`
triggers the ring and is added, `input` only triggers (an ambiguous abbreviation that as a
prefix wildcard would flood the hits), `target` is only added. A multi-word member of a synonym
ring goes into the query as a phrase and never triggers. Applied expansions appear in the hints
and in the ladder trace.

Rings are a group setting, resolved like the levels and the research prompts: a group's own
rings once it has saved some, else the installation's; the installation's own once the global
admin saved them, else the ones shipped in `python/app/seed/search_rings.json`. Whether a scope
has its own is the setting `search_rings[@<group>]`, so an empty list of one's own stays empty.
The group comes from the turn (`access.GROUP`) or the request, so the agent's search and the UI
search read the same rings. Group admins edit them on the "Recherche" tab of the group page
(CSV import and export), the global admin the installation's on the "Installation" tab of the
admin page (`GET/PUT
/api/groups/{id}/search-rings`, `GET/PUT /api/search-rings`). A compiled scope is cached for
`CACHE_S` and forgotten on save.

A ring also spells vocabulary values (since 2026-12-04): a ring with a member that equals a value
of a vocabulary group makes every member a spelling of that value, so a filter on any member
finds files stored under the value, facet counts merge them, and `llm.extract` can list them
(see [vocabulary values](./data-model#vocabulary-values-and-their-spellings)). Roles do not
matter there. A ring that holds two values of one vocabulary group spells none of them; the
editor shows a warning on it after saving, and the save goes through. The vocabulary aliases
that said this before (2026-11-30) were moved into the installation's rings.

**Design rationale.** The rings act at query time and never touch the index: no step key moves,
nothing is recomputed, so they are a setting and not a pipeline parameter. Until 2026-11-30
they were Python literals in `shared.py` with one department's joining processes and alloys,
which broke exactly here the rule that the core holds no knowledge of a discipline. The search
code now names none of them (guard `test_the_search_knows_no_material.py`); the shipped file
reproduces the old literals exactly, so an installation searches as before until somebody edits
its rings.

A query language with field prefixes (for example `titel:` or `verfahren:` in German) is parsed
in the browser (`js/app/src/lib/query/registry.ts`) and compiled into filters.

## Vector arms

`backend/data/embeddings.py` builds one dense arm per **vector channel** the pipeline
declares (`graph.vector_channels`): one per item type that a `store.item` node embeds, plus
evidence units and visual vectors where present. The query is embedded once with the same
model as the channel (`prefetch_query` runs while the keyword ladder queries the index).
Vector matrices are loaded per (type, step key) and cached; masking by project happens after
scoring.

A channel names the step that produces its kind (`work._produced_by`), so a vector arm reads
exactly the items that step made, and the trace can say which.

### Passages vs. pages

A text-RAG pipeline does not embed pages. `text.chunk` cuts the element text of a part
deterministically into overlapping passages (`mpa/passage`), and `store.item` embeds each
passage together with its context line (document, page, section — the `label`). Pages keep
the full text for keyword search and `read_page`, but no vector (`embed: false`).

A passage is indexable but not citable and never in the full-text index. When a vector arm
finds a passage, the hit is **reported at its page** (`_at_passage`, `_passage_arms`): the
citation contract stays at the page level, and the same page found by the keyword ladder and
by three passages is one hit.

### Deep readings are reported at their page

A deep reading (`mpa/analysis`, written by `vision.analyze`) is a separate item beside the
page's text, never its reading. It is indexed under its own type, which the keyword ladder
does not search. So retrieval adds one keyword arm per such type (`keyword:<type>`,
`embeddings.reported_upward`) and walks each hit up to its page. A number that only a diagram
carries is thereby findable by the number, not only by meaning. The hit carries
`matched_type`, so the reranker reads the matched words first — also when the keyword ladder
found the same page by its text and that hit came first (`found_below`, see below).

## Fusion

Arms are fused with Reciprocal Rank Fusion (`embeddings.rrf`, `K_RRF = 60`) **by address**:
the same item found by several arms is one hit (`_fuse_key`). Each arm reports `count` and `ms`
(and `error` if it failed — a broken arm degrades the search, it does not take it down); these
records go to the trace and to the agent's live feed.

Three rules keep the analysis level of a file from posing as relevance:

- **An item counts once per arm, at its best rank.** Three passages of one page in the passage
  arm are one vote for the page, not three.
- **Arms fuse by signal family** (`embeddings.arm_family`): `lexical` (the keyword ladder and
  the `keyword:<type>` arms), `dense` (the text vector arms), `visual`. Within a family an item
  takes its best rank; RRF sums across families. Summed per arm, a page analysed at every
  level stood in four arms and one analysed at the lowest in BM25 alone.
- **Each arm keeps its best in the reranker's pool** (`rrf(reserve=)`, `RERANK_RESERVE` per
  arm, only when a reranker runs). A page only BM25 can see — a file at the lowest level has
  no vectors, a file analysed on request only its text half until it is in scope — is then
  judged by the cross-encoder instead of losing its place to pages several arms agree on.

What other arms found *below* an item (a passage, a deep reading reported at its page) rides
along on the fused hit as `found_below`.

## Reranking

The fused pool goes to a cross-encoder (`backend/services/rerank.py`, `/v1/rerank` on the
model service): the pipeline's `retrieval_params.reranker_model`, or — where the pipeline
names none — the house default `MPA_RERANKER_MODEL` (`qwen3-reranker-8b`), taken only where
`MPA_OPENAI_COMPAT_MODELS` serves it (`configs.reranker_of`). A pipeline that sets
`reranker_model: ""` reranks with nothing. The cross-encoder is the one judge that reads every
candidate the same way whatever level its file was analysed at.

Per candidate it reads at most `EXCERPT_CHARS` (1,200): a context line (report and place), the
words that matched below the candidate (`found_below`, `matched_type`), then the candidate's
own text around where the search terms stand (`rerank.window`), not the head of the page. The
bound is per pair — a cross-encoder scores each pair on its own; the former 400 characters were
sized for a listwise LLM rerank that read thirty candidates in one window. The service wraps
query and document in the model's template itself; a question is sent bare
(`rerank.instructed` adds an instruction where a task is not "does this answer it", see
[Evidence](#evidence-which-sentence-a-citation-rests-on)).

Qwen3-Reranker scores are probabilities. Where the best candidate of a search scores below
`MPA_RERANK_WEAK_SCORE` (0.15), the tool result says that no hit clearly answers
(`search.rerank_weak`), so the agent tries other terms or names a gap — possibly a report that
is only superficially analysed, which the lead can have analysed (`request_analysis`) —
instead of answering from the least bad page. The best score travels in the retrieval record
(`rerank.best`).

For figures, a multimodal reranker receives the crop image (`rerank_figure_hits`, drawn by
`visuals.png`). A failing reranker leaves the fused order and adds a hint.

## Masking: who may see a hit

Every reader goes through one clause, `shared.holdings_sql`: the projects of the current group,
projects shared into it, and the person's own chat uploads. Vector arms mask after scoring;
doors addressed by id (`/api/content`, item media, `/api/doc`, `/api/evidence`) answer 404 for
anything the viewer may not see. See [Access and sign-in](./access-and-auth).

## Which data state is read

`configs.resolve_data_state` decides whose projection a search reads, first match wins:

1. a run the request names (its pin addresses exactly that run's rows),
2. a pipeline a comparison column names (its head),
3. the adopted run of the asker's group,
4. the primary pipeline's head.

`shared.with_state` resolves this once and carries it in the filters, so keyword and dense
arms never read two different pipelines.

### Reading as if

A data state can be read **as if** fewer aspects had been computed
(`resolve_data_state(as_if=)`, `seen_as_if`, `shared.as_if_sql`). This only takes away: rows
whose producing step — or the step whose words they are, `item_text.source_step` — needs an
aspect outside the chosen levels disappear, and so do rows that exist only because of a
demand. The comparison lab uses it as a third axis: one column can answer "on minimal", another
"on standard", over the same database (`AgentRequest.as_if`). Every tool and worker of that
column reads as if.

## Evidence: which sentence a citation rests on

When a person clicks a citation number, the browser sends the sentence around it (the claim,
`lib/claim.ts`) to `POST /api/evidence`. `backend/services/evidence.py` reads every reading of
the cited item, splits it into sentences, and ranks them against the claim:

1. **Cross-encoder** (`method: rerank`): one call of the house reranker scores every sentence,
   told to check that the sentence states the claim with the same value
   (`RERANK_INSTRUCTION`). Asked bare, the model judges whether a sentence is on the topic of a
   statement; measured on the house reranker, a sentence on another value of the same property
   scored 0.67 bare and 0.10 with the instruction, while the sentence that states the claim
   stayed at 0.99. Below `SUPPORT_MIN` (0.5) no sentence carries the claim: nothing is painted
   and the response says `unsupported`. A share of the lexical bonus breaks ties
   (`RERANK_TIE_WEIGHT`). The call gets `RERANK_TIMEOUT_S` and never waits for a cold service.
2. **Dense** (`method: dense`), where no reranker answers: cosine similarity through the corpus
   embedder, plus a bonus for every number of the claim a sentence repeats (`NUMBER_WEIGHT`) — a
   measured value is what a test-report claim is about — and a smaller one for shared word
   stems (`STEM_WEIGHT`).
3. **Lexical** (`method: lexical`), where the embedder does not answer in time
   (`EMBED_TIMEOUT_S`): the bonus alone.

Up to `MAX_SENTENCES` verbatim sentences come back; the viewer paints them on the cited page
(`PluginFocus.passages`) and falls back to the search words where it finds none. Nothing here
judges whether the claim is true — that is the [verifier's](./research-agent) job and,
finally, the reader's; `unsupported` only says that this passage does not state it.

## The methods report

The **Methods** tab of the comparison area (`/compare/methods?runs=`, `GET /api/admin/methods`,
`backend/data/methods.py`; without a browser `tools/methods_report.py`) answers two questions
before any ranking of answers means something:

- **Is a run really through?** Items in scope, still open, finally failed, vectors actually
  stored, texts without text, truncated inputs — per embedding step, read from the rows.
- **What is it made of?** Which step's text a vector is made from, which model embeds it,
  which vector channels exist, which vectors are shared between runs, what the question
  catalogues read, and which fields differ.

It is read-only, works on an empty instance, counts in the background (answers `computing`
until done) and lets an unreadable run cost only its own row.

## The ready-made pipelines

Two pipelines describe complete retrieval methods and are generated from seed scripts:

- [Text RAG](./pipelines/text-rag) — passages with a context line, hybrid search,
  cross-encoder reranking.
- [Deep multimodal RAG](./pipelines/deep-multimodal) — the same search over a corpus that a
  large vision model has read in depth.

Both pages are generated exports (`--export` of the seed scripts) with node tables,
parameters and an importable JSON block.
