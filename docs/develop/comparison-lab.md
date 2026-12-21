# Comparison lab

The comparison lab answers one question: which combination of answering model, data
state and analysis level gives the best cited answers on *this* corpus? It is one
tool under `/compare` with three working modes, switched by one tab row
(`components/compare/CompareTabs.vue`) that only the global admin sees:

| Tab | Route | What it does |
|---|---|---|
| Direct | `/compare`, `/compare/:id` | One prompt, several columns side by side, live and steerable |
| Catalogues | `/compare/catalogs`, `/compare/catalogs/plan`, `/compare/catalogs/:runId` | A question catalogue answered unattended by every configuration, then reviewed blind, judged by a local model and ranked |
| Methods | `/compare/methods` | Whether the data state behind a column is what it claims to be |

Every answer in every mode is a **full agent run** — the same engine, prompts and
toolset a person gets in the chat. A comparison of a stripped-down variant would
measure something users never see.

::: warning Strictly local
Nothing in the lab leaves the house. A cloud model is refused as a column, as a
candidate and as a judge (`err.model.external`, `llm.is_external`); the worker fails
any legacy cloud column instead of transmitting. An unattended run has nobody in
front of a gate, so there are no gates to pass.
:::

## Who compares

The direct comparison is a group's (since 2026-12-14): its columns choose among the
data states of the group one reads in (`/api/configs`), so comparing them is that
group's business. `access.may_compare` says who may: the global admin always, the
group's admins always, its members once the admins switched on the group setting
`comparison_for_members@<group>` (`GET/PUT /api/groups/{id}/comparison`, group page
tab "Settings", `GroupComparison.vue`), a guest never. `/api/auth/me` carries it as
`canCompare`; it shows the rail button (top section, beside agent and history), opens
the routes `compare`/`compare-run` (`comparerOnly`) and the composer's data-state
picker (`DataStateSelect.vue`, the same value as the settings dialog,
`useDataStateChoice`). On the server `deps.require_comparer` guards every
`/api/comparisons` route and, on `/api/agent`, `as_if` and resuming a stored column.
The catalogues and the methods stay with the global admin: a catalogue run spends the
shared model services overnight, whichever group asks. A group switch resets the
comparison, whose columns name runs of the group left. Guard
`test_a_group_opens_the_comparison_to_its_members.py`.

**Design rationale.** Who may compare is a property of the group, not of the account: the data states
compared are the group's, and its admins know whether their members should weigh one
pipeline against another. Off by default, because a column runs a full agent turn on
the shared services.

## Direct comparison

`components/agent/ComparisonView.vue` with one `ComparisonPanel` per column; the state
lives in `stores/comparison.ts`, so leaving the page does not end a running
comparison.

- **A column has three axes:** the answering model, the data state
  (`pipeline_runs.id`, `null` = the adopted run, its name frozen in `run_label`) and
  the analysis levels it reads that state *as if* it had been analysed for
  (`aspects` → the request's `as_if`; see [Retrieval](retrieval)). `request_analysis` is
  refused inside a comparison, so a column cannot change what it is measuring.
- **The shared prompt is sent to each column in turn**, one after the other: the
  local checkpointer serialises, and models on one GPU would evict each other.
  "Side by side" means next to each other, not at the same time. After the shared
  start every column is continued independently.
- **A panel is the chat.** Panels run on the same stream core as the agent column
  (`lib/agentStream*.ts`): subagent rows, tool steps with clickable hits, "answer
  now" and steering, swarm workers inline (`SwarmInline`), verification marks.
  Citations open through the one door (`viewer.openCited`) beside the comparison.
- **Each answer is timed.** `elapsedMs` per agent turn, stored as
  `comparison_messages.elapsed_ms`, and one log line per answer. The comparison is
  one of the few surfaces that shows durations (`SHOW_DURATIONS`).
- **History.** A signed-in comparison is written as it runs
  (`/api/comparisons`, `services/comparison_history.py`): the shared start creates
  the record, each settled turn appends its column's nodes, the column set follows
  the view. Changing a column's model or data state clears its transcript — mixing two
  set-ups under one column would record something that never ran. Tables:
  `comparisons`, `comparison_columns`, `comparison_messages`.

## Catalogue runs

### Lifecycle

```text
upload catalogue ─► plan the run ─► worker answers (overnight) ─► judge pass
                                                                     │
                     leaderboard / CSV  ◄── blind human review ◄─────┘
```

1. **Upload** a catalogue (`EvalCatalogsPanel.vue` → `POST /api/eval/catalogs`). The
   response previews the questions and the detected expected answers.
2. **Plan** the run in the planner (`EvalPlanView.vue`, `lib/evalPlan.ts`): a fixed
   topology on a VueFlow canvas in the pipeline editor's card vocabulary — catalogue →
   configuration columns (1–16) → judge → review and leaderboard. Edges are derived,
   not drawn: what varies in a comparison run is what the stations do, not how they
   wire. The left column holds the run frame (name, budget per answer, corpus
   filters), the inspector the selected station. `PlanVariants.vue` fans one column out
   factorially (models × data states × thinking), one column per crossing.
   `planEstimate` previews items and judge calls; `planProblems` mirrors the backend's
   refusals before submitting.
3. **Create** (`POST /api/eval/runs`): items = questions × configurations, status
   `running`. A configuration is `{model, config_id, label, think}`; `config_id` is the
   pipeline whose data state the retrieval reads (`null` = primary), the label defaults
   to "model · data state".
4. The **worker** answers, the **judge** follows, people **review** in the morning.

### Catalogue formats

`services/eval_catalog.py`, `parse_catalog(filename, data)` → `(questions,
warnings)`, chosen by extension:

| Format | Rule |
|---|---|
| CSV | delimiter sniffed; a header names the question column (`frage`, `question`, `prompt`, …) and optionally the expected answer (`soll`, `musterantwort`, `expected`, `answer`, `gt`, …); header-less single column = one question per line; header-less multi-column is refused |
| XLSX | first sheet, same header logic |
| JSON | a list of strings, a list of objects, or `{"questions": …}` (German keys accepted) |
| TXT | one question per non-empty line, `#` lines are comments |
| MD | list items are questions; an indented `Soll:` / `Antwort:` / `Expected:` line is the expected answer |

Limits: 500 questions (`MAX_QUESTIONS`), 5 MB upload, questions from 5 characters.
Duplicates are reported, not dropped (a catalogue may repeat a question on purpose).
A header-less multi-column file is refused because guessing the question column would
grade the wrong text all night.

### The batch worker

`services/eval_worker.py`: one daemon thread started from the lifespan, gated by
`MPA_EVAL_WORKER` (default on, off in tests). Work is derived from the database
state; every finished item commits on its own.

- **Configuration-major, one item at a time.** All questions of one configuration,
  then the next: large models on shared GPUs evict each other, and the night needs
  reliability, not throughput.
- **Same engine.** `agentgraph.run_turn_events(question, model=, config_id=,
  filters=, think=, lang=)`. The answer, the source registry, a compact step protocol
  (tools, counts, durations, subagents; `_Collector`) and stats are stored on the
  item. Each attempt gets a fresh thread (`eval-<run>-<item>-<suffix>`).
- **Nobody is there to answer.** A clarifying question gets one standing reply that
  nobody is available (`eval.batch_no_followup`); a second one forces the answer
  (`finalize`). The toolset stays the live one, so a catalogue answer is comparable to
  a live answer.
- **Budget per answer.** Wall clock `item_budget_s` (default
  `MPA_EVAL_ITEM_BUDGET_S` = 900 s, bounded 60–3600 s per run). Over budget, the stream
  is closed and the thread is forced to answer from what it has, the same mechanism as
  the "answer now" button (`MPA_EVAL_FINALIZE_BUDGET_S` = 300 s for that round). A
  slow item yields an honest partial answer instead of an empty error.
- **Restart-safe.** At startup, orphaned `running` items return to `pending` and a
  running judge pass to `pending`; `paused` / `cancelled` are respected between items.
  A failed item is retried once, then marked `error`; one item never ends the night.
- **Second in line.** Everything a pass spends travels as request class `eval`
  (`llm.request_class`), priority 5 on the model services: a person's research goes
  first.
- **Scope.** The worker reads as nobody in particular, i.e. across every project. This
  is why reading and voting are admin-only too.

### The local judge

`services/eval_judge.py`, always a local model through `llm.chat_raw`. Two
procedures, chosen per question by whether the catalogue has an expected answer:

- **Ground-truth grading** — one call per answer: verdict `richtig | teilweise |
  falsch`, points 0–100, a short rationale. Judged on substance only, not style or
  length; extra correct information is no error, invented statements are.
- **Listwise ranking** — all answers of a question in **one** call, best first,
  criteria in fixed order: correctness, citability, completeness, precision. Run
  twice with the order reversed against position bias; the mean rank counts, and a
  `rank_note` records disagreement. Pairwise duels would cost k·(k−1) calls per
  question — a second night just for verdicts.

The judge sees the answers numbered in the same blind order as the reviewers, never the
configuration names. Answers are trimmed to 2,000 characters (`ANSWER_CHARS`), JSON
is parsed tolerantly. The run creator may add guidance that is appended to both
prompts as subordinate criteria (`GUIDANCE_NOTE`). Prompts are German like every
house prompt — translating them would change behaviour. Re-judging (`POST
/api/eval/runs/{id}/judge`, optionally with another model) replaces only automatic
verdicts, never human votes. If the judge model is also a candidate, the planner warns
("judge grades itself") but allows it.

### Blind review

`EvalReview.vue`, question by question. The answers appear as "Answer A/B/C" in an
order that is fixed per (run, question) (`evals.blind_order`, seeded shuffle), as full
answer renderings: the same Markdown, the same citation pills, the step protocol
foldable, citations opening the cited page without leaving the review. The expected
answer sits folded at the top. The vote — pick one, tie, or none usable — comes
first; then configuration names, judge verdicts and timings are revealed (the
`reveal` block). Uncovering without voting is possible and recorded as `revealed`.
One vote per person and question (`UNIQUE(run_id, question_id, user_id)`). Revealing
only after the vote avoids anchoring on the configuration or the judge.

### Leaderboard and export

`EvalResults.vue`, `GET /api/eval/runs/{id}/results`: per configuration the human
picks, judge grades (mean points, mean rank, counts of correct / partial / wrong), mean
duration, errors, and the human↔judge agreement count. `GET …/export.csv` exports the
leaderboard and the question × configuration matrix.

### API

All routes in `api/routes/evals.py` require a global admin (`require_admin`).

| Route | Purpose |
|---|---|
| `POST /api/eval/catalogs?filename=` | upload and parse a catalogue |
| `GET /api/eval/catalogs`, `GET /api/eval/catalogs/{id}` | list, detail |
| `DELETE /api/eval/catalogs/{id}` | delete (refused while a run uses it) |
| `POST /api/eval/runs` | create a run (`EvalRunRequest`: `catalog_id`, `name`, `configs`, `judge` {`model`, `guidance`}, `filters`, `item_budget_s`, `lang`); at most 16 configurations |
| `GET /api/eval/runs`, `GET /api/eval/runs/{id}` | list with progress, detail |
| `POST /api/eval/runs/{id}/pause` · `/resume` · `/cancel` | steering, effective between items |
| `DELETE /api/eval/runs/{id}` | delete with items, verdicts and votes |
| `POST /api/eval/runs/{id}/judge` | (re-)run the judge |
| `GET /api/eval/runs/{id}/questions` | questions with item state and own review state |
| `GET /api/eval/runs/{id}/questions/{qid}` | the blind answers, expected answer, `reveal` |
| `POST /api/eval/runs/{id}/questions/{qid}/review` | vote (`best_item_id` or `verdict` `tie`/`none`, `notes`, `revealed`) |
| `GET /api/eval/runs/{id}/results`, `…/export.csv` | leaderboard, CSV |

The run pages poll every 5 s while visible and something is running; a night run
needs no second-level latency.

### Data model

Defined in the core schema (`db_sqlite.SCHEMA`, `db_postgres.PG_SCHEMA`):

| Table | Holds |
|---|---|
| `eval_catalogs` | name, upload filename, creator |
| `eval_questions` | question, `ground_truth`, spare columns as `notes` |
| `eval_runs` | status (`running`/`paused`/`done`/`cancelled`/`error`), `judge_model`, `judge_state` (`off`/`pending`/`running`/`done`/`error`), `options` JSON (`lang`, `filters`, `item_budget_s`, `judge.guidance`) |
| `eval_run_configs` | label, model, `config_id` and its frozen name, `think` |
| `eval_items` | one per question × configuration: status, attempts, duration, answer, sources, steps, stats, `thread_id`, error |
| `eval_judgments` | `kind` `gt`/`rank`/`rank_note`, verdict, score, rationale, detail |
| `eval_reviews` | the human vote: `best_item_id`, `verdict` `pick`/`tie`/`none`, notes, `revealed` |

## Methods

`/compare/methods` (`GET /api/admin/methods`, `backend/data/methods.py`,
`lib/methods.ts`; without a browser `tools/methods_report.py`) answers the question
before every leaderboard: is the data state behind a column what it claims? Per run a
verdict (complete, running, incomplete, with failures, without vectors); per
embedding step scope, vectors, open and finally failed items, texts without content
and truncated texts; the text sources with their models; what the question catalogues
read; the fields of chosen runs side by side with differences marked. A run is done
when nothing in its graph is open and nothing has finally failed, counted from the
rows. Read-only, counted in the background (the page asks again while the answer is
`computing`).

Important for catalogues: a catalogue column reads the **head** of its pipeline
(`config_id`), not a fixed run. The Methods tab shows whether that head is a run (and
how complete) or a draft changed since the last start; a leaderboard over a changed
draft measures what stands under its new keys.

## Not built

- No time-of-day scheduler: "overnight" means create in the evening and start.
- No parallel item execution; no automatic clean-up of item checkpoints (the
  `thread_id` is kept, which would also allow continuing an item as a chat).
- No per-answer verification pass in catalogue runs; the judge rates citability
  summarily.
- Human↔judge agreement is a count, not a kappa statistic.
- No DOCX catalogues: CSV and XLSX are the exchange formats, and Word can save both.
