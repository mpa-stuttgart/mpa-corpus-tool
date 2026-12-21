# Research agent

The research agent answers questions over the holdings with page-exact citations. It lives in
`python/app/backend/services/agentgraph/` and is built on LangGraph. This page describes the
graph, the tools, the event stream the browser reads, how the agent stays inside its context
window, the swarm of subagents, and the checks that run on every answer.

For how a search inside a tool call works (keyword and vector arms, reranking), see
[Search and retrieval](./retrieval). For the user's view of the same features, see the
[user guide](../guide/research-agent).

## Package layout

| Module | Responsibility |
|---|---|
| `__init__.py` | Turns LangChain/LangSmith telemetry off at import time; public entry points. |
| `config.py` | Limits and switches (`MPA_AGENT_*`, `MPA_SWARM_*`, …) and the engine's localized strings. |
| `model.py` | `make_llm()`: the chat model for a turn, waking a sleeping model service first. |
| `graph.py` | The `State`, the four nodes, routing, the checkpointer factory. |
| `engine.py` | `run_turn_events` / `resume_turn_events` / `resume_from_chat_events`: turns as event generators. |
| `tools.py` | Tool schemas and handlers for the lead agent and the workers. |
| `sources.py` | The source registry: every cited place gets a stable number `[Quelle N]`. |
| `subagents.py` | The worker loop, digests, check-ins, folding. |
| `swarm_control.py` | The in-process registry of a running research and its swarms: the event queue, the finish an abandoned stream triggers, the board. |
| `stand.py` | The "Stand": a running summary of the research, kept by a small model. |
| `ledger.py` | The progress ledger of the lead agent. |
| `verify.py` | Claim-by-claim verification of an answer and in-place mending. |
| `progress.py`, `narrator.py` | Short side calls that tell the person where the research stands. |
| `research_prompts.py` | The registry of prompts a group may rewrite. |

LangGraph and LangChain imports are lazy (inside functions), so the base installation does not
need the `agent` dependency group to import the backend.

## The graph

```text
                          no tool calls
START --> compact --> agent ------------> verify --> END
  |          ^          |
  |          |          | tool calls
             +------- tools ------------> END   (a question to the person is pending)
```

- **compact** runs before every `agent` round and is a no-op below the trigger. It keeps the
  transcript inside the model's window (see [Context management](#context-management)).
- **agent** is one model call with the round's tools bound. It appends the assistant message,
  counts the round and moves the model's reasoning into the trace.
- **tools** executes all tool calls of the round sequentially. Being the only writer of the
  source registry and the working memory within a step, it can overwrite those channels
  safely. `delegate` fans out to workers *inside* this node.
- **verify** checks the answer against the cited pages before the turn ends.


### State and checkpoints

The state (`graph.State`, persisted per `thread_id`) holds the messages, the source registry,
the working memory, the round counter, the trace, an open question (`pending`), the swarm tier
and worker model, the Stand, the ledger, the verdicts and the repair flags. Every field must
also appear in `graph._state_schema()`: LangGraph creates one channel per entry and silently
drops values it has no channel for.

The checkpointer is a `PostgresSaver` when `MPA_DB_BACKEND=postgres`, otherwise a
`SqliteSaver` on a separate file (`MPA_AGENT_CHECKPOINT_DB`, default
`data/agent_checkpoints.db`), never the index database. A thread is a chat: a new thread
starts through `run_turn_events`; any follow-up — an answer to a question, a follow-up
question, a steer, "answer now" — goes through `resume_turn_events`, which restores the thread
in any process. Running a new turn on an existing thread would reset the round counter and the
registry, so the engine never does that.

Turn configuration (language, model, filters, data state, `as_if` levels) travels in
`RunnableConfig.configurable`, not in the state: it describes the frame of a turn, not its
history.

## Tools

| Tool | Lead | Worker | Purpose |
|---|:-:|:-:|---|
| `search` | yes | yes | Retrieval over the holdings in the mode of the data state (keyword, vector, or both fused), with the filter arguments the current catalogue declares. |
| `search_document` | yes | yes | The same inside one named document. |
| `filter_reports` | yes | no | Document-level listing by metadata fields. |
| `find_figures` | yes | yes | Pictures and figures of a document. |
| `read_page` | yes | yes | Full text of one page (or other part). |
| `document_info` | yes | yes | Metadata of one document. |
| `request_analysis` | yes | no | Asks the pipeline to analyse a file or item *now* (a demand, see [Pipeline engine](./pipeline-engine)). |
| `ask_user` | yes | no | One question back to the person; pauses the turn. |
| `memory_write` / `memory_read` | yes | yes | Working memory of the thread. |
| `delegate` | subagents on | no | Sends a wave of workers. Offered only in a turn asked with subagents switched on; the lead decides whether and how. |
| `share` | no | yes (board) | Posts a note on the swarm board. |

The tool list is built per turn (`tools.tools_for`, `tools.subagent_tools`) because the filter
arguments come from the field catalogue of the adopted run, which can change while the process
runs. Tool schemas and descriptions are German on purpose: they are prompt text, and
translating them would change the model's behaviour.

Each tool result that names places returns display rows (`results`) on its `done` event; the
page draws them as clickable hits. Working memory is per thread: a worker gets a copy of the
notes that share the most word stems with its task (`SUBAGENT_MEMORY_NOTES` in
`SUBAGENT_MEMORY_CHARS`) and its new notes flow back.

Every place a tool shows is registered in `sources.py` and gets a number that stays stable for
the whole thread, also across processes. The answer cites `[Quelle N]`; the page resolves the
number to a document and an address and opens the cited sentence.

## The event stream

`POST /api/agent` with `stream: true` answers with Server-Sent Events, one JSON object per
`data:` frame, closed by `[DONE]`. The shapes are declared in
`js/app/src/lib/agentStreamEvents.ts` and reduced into a message in `lib/agentStream.ts`.

| `type` | Meaning |
|---|---|
| `session` | First frame: the thread id, so the page can steer the run before it ends. |
| `phase` | A step of the turn: `node` says which part, `status` what happened. |
| `result` | End of the turn: `status` `done` (an answer) or `followup` (a question back), the answer text and its sources. |
| `error` | A turn that failed, with a localized `detail`. |

`phase` nodes: `model` (waking/choosing the model), `llm` (a round), `thought` (reasoning;
`delta` tokens, `settle` when the model starts writing, `done` with `said` for words beside a
tool call), `answer` (`delta`, and `patch` with `edits` after a mended sentence), `tool`
(`active`/`done` with `count`, `results`, retrieval metadata), `progress` (where the research
stands), `compact`, `verify` (`active`, `claim`, `mending`, `done`), `ledger`, `swarm` and
`subagent` (see below), `followup`.

A recording of every event shape the backend sends lives in
`js/app/src/lib/stagedStreamRecording.json`. `test_the_page_reads_the_stream_it_is_sent.py`
drives real scenes through the graph and compares, and `stagedStreamRecording.test.ts` replays
the recording through the page's reducer. After an intentional change:

```bash
RECORD_STAGED_STREAM=1 uv run pytest python/app/tests/test_the_page_reads_the_stream_it_is_sent.py
npm test --workspace app -- stagedStreamRecording
```

### Steering, answer now, leaving

While a turn runs, text typed into the composer is a steer: the page aborts the stream and
resumes the same thread with `steer: true`; the text reaches the model as a course correction,
the round count does not reset. "Answer now" resumes with `finalize: true`: the next round
runs without tools and answers with what it has. When the client leaves a stream, exactly that
run is abandoned (`swarm_control.let_go`): the agent node hangs up, open tool calls get stubs,
a running swarm merges. The continuation waits for the old run to settle
(`MPA_SWARM_FINISH_WAIT_S`) and takes over what it had finished.

## Context management

The agent works against the real window of the model it talks to.

- **Counting at the engine.** Tokens are counted by the serving engine
  (`llm.count_tokens` through `/proxy/<slug>/tokenize`, with the tool schemas, cached, 2 s
  timeout); the window comes from `MPA_OPENAI_COMPAT_NUM_CTX` or the engine's `max_model_len`.
  A characters-per-token estimate is only the fallback.
- **Window fitting.** The output budget of a round is clamped to what is left (`fit()`,
  `MPA_AGENT_ROUND_PREDICT_MIN`, `MPA_AGENT_WINDOW_MARGIN_TOKENS`). If the engine still rejects
  a request as too long, the round is retried once with a budget taken from the error message
  or with the largest recent tool result shortened; the real count becomes a calibration anchor.
- **Compaction.** From `MPA_AGENT_COMPACT_TRIGGER` × window on, `compact_node` shortens the
  transcript to `MPA_AGENT_COMPACT_TARGET` × window, keeping the last
  `MPA_AGENT_COMPACT_KEEP_ROUNDS` rounds verbatim. Keeping whole recent rounds matters for
  prefix caching on the engine and keeps the agent from repeating searches it just made.
- **The Stand.** A small model (`MPA_STAND_MODEL`, never external) folds each finished round
  in the background into a structured summary: question, findings, evidence, open points,
  hints, not found — with `[Quelle N]` only from the transcript. At compaction it replaces the
  old messages as *one* block behind the question; only what remains gets stubs. The page shows
  a "history condensed" row (`compact` event with before/after tokens).
- **Reopened chats.** A stored chat whose transcript exceeds `MPA_CHAT_REBUILD_STAND_RATIO`
  of the window is continued from a Stand, with the last `MPA_CHAT_REBUILD_KEEP_TURNS`
  messages verbatim.

## The swarm

A swarm is research with several workers in parallel, and it is the lead agent's
(2026-11-29). The composer's **Subagents** button is a switch: with it on, a turn runs in the
tier `swarm` (`AgentRequest.subagents`), the lead is offered `delegate` and a note under the
question tells it that it decides whether a split pays off (`swarm.offered`). It chooses how
many directions a wave has, and whether to send another one where something is missing. With
the switch off a turn is `manual` and has no `delegate`; a call the model names anyway is
answered as an unknown tool. The switch is read per turn: a follow-up with it on is a swarm
whatever came before, one with it off is not. A course correction and "answer now" keep the
tier of the turn they belong to.

Nobody plans, reviews or steers a wave from the page: there is no plan door, no review of a
wave, no stop, hint, redirect or answer for a single worker, and the person does not write on
the board. The page watches — the swarm column shows every worker, its steps, its finds, its
answer and the board. "Answer now", a course correction or leaving the stream finish the swarm
as a whole (see [Steering](#steering-answer-now-leaving)).

Workers run on `MPA_SUBAGENT_MODEL` (or the lead's model), without reasoning by default
(`MPA_SWARM_WORKER_THINK`). At most `MPA_SWARM_MAX_ACTIVE` swarms run at once; another one
waits (`swarm`/`waiting`). One `delegate` call runs at most `subagents.WAVE_MAX_TASKS` tasks;
`MPA_SWARM_FANOUT_MIN/MAX` is only what the tool suggests.

### Workers

- **Events.** `subagent` `active` → `progress` / `thought` / `outcome` / `found` / `report` /
  `stand` / `stalled` / `ceiling` → `done` | `stopped` | `error`. `outcome` says what each tool
  call brought (hits, how many new, or `repeat_of` an earlier call); `found` posts places with
  a `find_key`, never a number.
- **Reports.** A worker of live research (class `interactive` or `swarm`) reports every
  `MPA_SWARM_REPORT_EVERY` steps; the report stands in its conversation for the older tool
  results. Eval and batch workers keep a budget (`MPA_SWARM_WORKER_MAX_STEPS`) and hand back
  a partial result at it.
- **Taking stock.** After `MPA_SWARM_STALL_STEPS` calls in a row without anything new (no new
  source; a memory note or a note on the board counts neither way, as for the lead's ledger) a
  worker writes its answer from what it has (`stalled`); every `MPA_SWARM_CHECKIN_STEPS` steps it
  states in three lines where it stands, what is open and what it would try next (`stand`,
  shown on the page) and goes on from that Stand; at `MPA_SWARM_LIVE_MAX_STEPS` it writes its
  answer (`ceiling`). Nobody is asked and nothing waits.
- **Folding.** A worker that goes on after taking stock carries its Stand, not its history
  (`subagents.fold_conversation`, `MPA_SWARM_FOLD_KEEP_ROUNDS`).
- **Digest.** A finished worker returns Result / Evidence / Not found / Open with
  `[Quelle N]`. Above `MPA_SUBAGENT_DIGEST_CHARS` the same model condenses it once; the full
  answer (up to `MPA_SWARM_ANSWER_CHARS`) still goes to the page.
- **The registry** lives in the process (`swarm_control`), so a deployment with several
  backend processes would need sticky routing per thread for a stream's continuation.

### The board

With two or more workers the swarm has a board (`swarm_control.Board`, `MPA_SWARM_BOARD`). A
worker writes with `share` — a finding, a contradiction or an open question, marked as observed
or interpreted, to all or to one worker. Each worker reads what is new for it before its next
model call. The page shows the board; only workers write on it. Contradictions and open
questions go to the lead under the digests.

### Merge and numbering

The digests come back to the lead inside the `delegate` result, whose size is budgeted from the
lead's window (`MPA_DELEGATE_RESULT_SHARE`, at least `MPA_DELEGATE_RESULT_MIN_TOKENS`; each
worker gets at least `MPA_DELEGATE_WORKER_MIN_CHARS`, cut at a word boundary with a note).
Workers cite with their own markers; the merge maps each `find_key` to one number in the
parent registry, and the `swarm`/`done` event carries that mapping (`numbers`), so a hit row,
a digit in the answer and a source in the list always agree. The finds two or more workers cite
on their own lead the merged result, fused by the rank each worker cites them at
(`subagents.agreed_finds`, reciprocal rank fusion as in the retrieval): they are the swarm's
strongest evidence and the cheapest check.

## Progress ledger

After each tool round the lead's progress is recorded in one prefilled line
(`ledger.py`, `MPA_LEDGER_MODEL`): `fortschritt= | schleife= | fehlt= | nächstes=`. The model defaults
to the Stand model; in the deployment that is the same 27B model the agent runs on
(`qwen3.8-27b-int4` in the Helm values), not a small model of its own. Rounds without progress
count as `dry_rounds`. At `MPA_LEDGER_STALL_ROUNDS` the lead gets a note to re-plan (in a
swarm: a differently framed wave for exactly what is missing); at `MPA_LEDGER_FORCE_ROUNDS` the
turn must answer.

**An empty round needs no judge.** Following the stuck detector of OpenHands, the obvious cases
are settled without a model call (`ledger.mechanical`). A round whose calls were all exact
repeats of earlier calls, or whose calls brought no new source (the registry did not grow),
counts as a dry round directly, with a mechanical entry (`mechanical: true` on the `ledger`
event, no model) and the log line `ledger round N: settled mechanically`. A round that
registered new sources is still judged by the model, because new sources do not mean progress.
A call that cannot bring a source (`memory_write`, `memory_read`, `request_analysis`,
`ask_user`, a worker's `share`) counts neither way, so a round of only such calls goes to the
model as before. After mechanical rounds the note to the lead names what the model last said
is missing. Thresholds and the exact-repeat brake are unchanged.

### What stops a turn

The round caps are runaway guards, not effort budgets: `MPA_AGENT_MAX_STEPS` for the lead and
`MPA_SWARM_LIVE_MAX_STEPS` for a worker of live research, both 60. What actually ends a turn is
the model's own answer, the ledger (a changed approach after `MPA_LEDGER_STALL_ROUNDS` dry
rounds, a forced answer after `MPA_LEDGER_FORCE_ROUNDS`), a worker's stall rule
(`MPA_SWARM_STALL_STEPS`), "Jetzt antworten" and the person. The lead and a worker mean the same
by "new" (`ledger.dry_call`): a call that grew the source registry brought something new, one
that did not was dry, and a call that cannot bring a source counts neither way. A lead round
without a new source is dry without asking the ledger model; a worker answers after
`MPA_SWARM_STALL_STEPS` dry calls in a row. The exact-repeat brake (`graph.STALLED_ROUNDS`, two
rounds of nothing but repeated calls) forces the answer as before; compaction keeps a long turn
inside the window. A guard only catches a loop that none of these stopped. Reaching it runs the
same finalize round as "Jetzt antworten" (no tools, an answer from what is there) and logs
`agent guard reached` or `worker guard reached`, so the comparison lab can count it.

How much effort a question deserves is said in the lead's default prompt, which a group may
rewrite: a single fact takes a few searches and no subagents, a comparison more rounds and, with
subagents on, two to four sub-questions, a broad survey one sub-question per aspect and a second
wave only for open points. A worker is told to answer as soon as its sub-question is answered.
Waves nobody watches (eval, batch) keep their budget, `MPA_SWARM_WORKER_MAX_STEPS`.

**Design rationale.** General-purpose agents run until the model answers; a small fixed cap
(20 rounds until 2026-11-30) cut off research that was still moving and took the decision to
stop from the parts that can judge it. If questions now run long without benefit, the ledger
thresholds are lowered, not the guard.

## Verification and mending

Every round that ends in an answer passes through `verify`:

1. `claims_of` splits the answer into claims: one sentence and one citation; a table row into
   its cells with the row label; a sentence with several citations at the citations.
2. **A value is looked up before the model is asked** (`value_check`, `missing_values`). Every
   number of the claim's prose, with its unit where one follows directly, must occur in the
   cited part's text. Both sides are normalised: decimal comma and point, thousands separators
   and thin spaces, Unicode minus, `±`, ranges written with a dash, "bis" or "to" (the first
   number of a range takes the unit of the second), `N/mm²` as `MPa`. A number counts as found
   where the part has it with the same unit or with no unit beside it, since a table states its
   unit in the head. Not looked up as numbers: a place in the report (`S. 4`, `Tabelle 3`), the
   cited file's own name, and a designation the part carries verbatim (`1.4301`,
   `EN ISO 6892-1`, `S355J2`), which is compared as a string. A number the part does not carry
   makes the claim `unsupported` with the reason `value_missing`, without a model call; the
   corrector is told which values are missing. Where every number is found, the model is asked
   as before: the lookup never upgrades a verdict. A bracket shared with other pages and a
   sentence read whole because its own part was too short are left to the model, and a figure
   stays unchecked. The closing log line (`… settled by value`) and the trace row (`by_value`)
   count the claims settled this way.
3. A model that did not write the answer (`MPA_VERIFY_MODEL`, default the Stand model, never
   external) judges each claim against the text of the cited page: supported, partly
   supported, not supported — or unchecked with a reason, which is never counted as supported.
   Budget `MPA_VERIFY_BUDGET_S`, `MPA_VERIFY_CONCURRENCY`, `MPA_VERIFY_MAX_CLAIMS`.
4. A sentence judged not supported is **mended where it stands**: one short call per sentence
   against the page the check read (`verify.mend`, `MPA_VERIFY_MEND_BUDGET_S`). A correction
   counts only as one line that keeps at least one and adds no new citation; `STREICHEN`
   removes the sentence. The answer stays visible (`verify`/`mending`), arrives as
   `answer`/`patch` with `edits`, and only the corrected sentences are checked again.

The digits in the answer carry their verdict (`data-verdict`). Nothing is verified after the
person pressed "answer now".

## Request priorities

Every model request carries a class, sent to vLLM as `X-Vllm-Priority` (lower is served
first; `llm.REQUEST_PRIORITY`):

| Class | Priority | Who |
|---|---|---|
| `interactive` | 0 | The lead agent of a chat |
| `swarm` | 1 | Workers of a swarm |
| `demand` | 2 | A requested analysis of one thing |
| `eval` | 5 | Evaluation runs |
| `batch` | 10 | Pipeline work |

Classes from priority 5 up additionally pass through per-process lanes (`MPA_BATCH_LANES`,
`MPA_BATCH_NIGHT_HOURS`). Side calls on their own threads (progress, Stand) carry the class of
the turn explicitly, because context variables do not cross threads.

## Prompts per group

The research prompts are not constants: each group may rewrite them per language
(`research_prompts.PROMPTS`): the lead's system prompt, the worker prompt, the Stand,
verification and mending, the ledger, the progress line, both narrator prompts and the picture
prompt. A group may also describe its holdings in one sentence, filled into every default as
`{holdings}`. Only declared placeholders are filled; an unknown one is refused with 422, and a
version equal to the default is not stored. Prompts are read at send time from the group of the
turn (`access.GROUP`), also on the threads of Stand, verification, narrator and workers.
Defaults name no department or subject area (guard `test_no_prompt_names_a_department.py`).
Group admins edit them under `GET/PUT /api/groups/{id}/prompts`.

## Nothing leaves the house

Every model call goes to in-house services through the model proxy. There are no external
models, no web search and no release dialog. What remains are refusals where bytes would
otherwise leave: `llm.is_external` is checked before every model the backend picks itself,
before waking a model for a turn, at `/api/agent` and in the comparison lab
(`err.model.external`), and `/api/models` lists no cloud model. LangChain tracing is switched off
at import. Guard: `test_nothing_leaves_the_house.py`.

## Running it without the browser

```bash
uv run python -m backend.services.agentgraph.engine "Which tests used a notched specimen?"
uv run python -m backend.services.agentgraph.engine --thread <id> "And at which temperature?"
```

The CLI prints the thread id, the answer, the working memory and the sources, and asks back on
the terminal when the agent asks a question. A call with `--thread` of an existing thread
continues it. It reads the same environment as the backend (database, model proxy).
