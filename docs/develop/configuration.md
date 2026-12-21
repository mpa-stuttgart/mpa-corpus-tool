# Configuration

The backend is configured through environment variables with the prefix `MPA_`. This page lists
what the core process reads, grouped by area, with the default from the code. Plugins and helpers
read a few variables of their own; they are listed at the end.

Where variables come from:

- **Development:** `uv run dev` / `uv run serve` read a `.env` in the repository root
  (`.env.example` explains it). Variables already set in the shell win. Without a `.env` the code
  defaults apply.
- **Deployment:** the Helm chart sets the variables it wires itself (database, storage, plugins,
  auth, model proxy) from structured values and secrets; every other `MPA_*` setting goes under
  `backend.config` in the values file. See [Deployment](./deployment).
- **The engine reads nothing.** The pipeline package `mpa_corpus` reads no environment variable;
  the core reads its `MPA_*` values once in `backend/services/corpus/__init__.py` and passes an
  `EngineConfig`.

Flags accept `1`/`0` (most also `true`/`false`). "Empty" means the variable is unset or blank.

## Core process

| Variable | Default | Meaning |
|---|---|---|
| `MPA_BIND_HOST` | `127.0.0.1` | Address `uv run serve` binds to. |
| `MPA_PORT` | `8040` | Port of the backend. |
| `MPA_RELOAD` | `1` | Watch mode of `uv run serve`; `0` in a deployment. |
| `MPA_API_THREADS` | `128` | Threads for the API's synchronous routes (Starlette's default is 40). Each may hold a database connection while it runs, so `postgres.maxConnections` carries these beside the scheduler's slices. |
| `MPA_CONTENT_TRANSFERS` | `256` | Chunk reads of `/api/content` that may wait on their store at once, in a pool of their own: a plugin's fetch does not queue behind the API's routes, nor they behind it. They hold no database connection. |
| `MPA_SHUTDOWN_TIMEOUT` | `10` | Seconds a shutdown waits for open connections (an agent stream or a directory agent would otherwise hold it forever). |
| `MPA_BASE_PATH` | empty | Path the app is served under (`/mpa-corpus`). Build argument of the gateway image and path of the session cookie. |
| `MPA_PUBLIC_URL` | empty | The instance's public address, used for links in mails. |
| `MPA_ANALYSIS_WORKER` | `1` | Run the scheduler and analysis in this process. Exactly one process of a deployment may schedule. |
| `MPA_RECONCILE` | `1` | Periodically ask storage providers whether the bytes behind the holdings moved, and adopt changes. One process only. |
| `MPA_RECONCILE_BATCH` | `25` | Files examined per reconciliation sweep. |
| `MPA_RECONCILE_INTERVAL` | `300` | Seconds between sweeps. |
| `MPA_EVAL_WORKER` | `1` | Run the comparison-lab worker (answers and judges evaluation catalogues). |
| `MPA_IMPORT_TOKEN` | empty | Token of the import door (`/api/import/*`, header `X-Import-Token`) for headless mass imports; a signed-in admin needs none. |
| `MPA_UPLOAD_MAX_MB` | `200` | Largest file accepted as a chat upload. |
| `MPA_QUERY_TIMEOUT_S` | `10` | Statement timeout of a search query; a runaway query becomes a message, not a hanging page. |
| `MPA_PFAD_PREFIX` | empty | Prefix shown before a file's relative path (for example the network share where originals live). |
| `MPA_TRACE_CHARS` | `2000` | Cap per string in MLflow trace spans. Tracing itself is on only when `MLFLOW_TRACKING_URI` is set. |
| `MPA_LOG_LEVEL` | `INFO` | Level of the server log for the backend and the pipeline engine running in it (`DEBUG`, `INFO`, `WARNING`, …). The engine's lines include a plugin slice's progress notes. |

## Database and storage

| Variable | Default | Meaning |
|---|---|---|
| `MPA_DB_BACKEND` | `sqlite` | `sqlite` or `postgres` (with `pg_textsearch` for BM25, `deploy/Dockerfile.postgres`). |
| `MPA_SQLITE_PATH` | `data/mpa.db` | SQLite file of the index. |
| `MPA_PG_DSN` | empty | Postgres connection string. |
| `MPA_BLOB_BACKEND` | `local` | `local` or `s3` for the original files. |
| `MPA_BLOB_DIR` | a directory in the checkout | Root of local blob storage. |
| `MPA_S3_ENDPOINT` | empty | S3-compatible endpoint. |
| `MPA_S3_BUCKET` | `mpa-corpus` | Bucket. |
| `MPA_S3_REGION` | `us-east-1` | Region. |
| `MPA_S3_ACCESS_KEY`, `MPA_S3_SECRET_KEY` | empty | Credentials. |
| `MPA_AGENT_CHECKPOINT_DB` | `data/agent_checkpoints.db` | SQLite file of agent checkpoints (only with `MPA_DB_BACKEND=sqlite`; Postgres uses its own saver). |
| `MPA_USAGE_RETENTION_DAYS` | `400` | Days the usage record keeps its hourly rows, slice intervals and storage snapshots ([Usage per group](./usage)). |

The schema is laid at every start (`ensure_schema()`, `CREATE … IF NOT EXISTS`); there is no
migration chain and no switch to skip it.

## Models

All model calls go through one model proxy. Native Ollama is served under `/proxy/ollama`;
OpenAI-compatible services (vLLM) under `/proxy/<slug>/v1`. The proxy root is derived from
`MPA_OLLAMA_BASE`.

| Variable | Default | Meaning |
|---|---|---|
| `MPA_OLLAMA_BASE` | `http://localhost:8080/proxy/ollama` | Ollama route of the model proxy; its root is the proxy for every other service. |
| `MPA_OLLAMA_BASES` | `MPA_OLLAMA_BASE` | Several Ollama endpoints (comma-separated) to spread a batch over. |
| `MPA_OPENAI_COMPAT_MODELS` | empty | `model-name=service-slug,…`: which model names run on which OpenAI-compatible service. A name not listed goes to Ollama. |
| `MPA_OPENAI_COMPAT_NUM_CTX` | empty | `model-name=tokens,…`: the window of each compatible service, so compaction measures against the real window. |
| `MPA_GPU_CONTROL_TOKEN` | empty | Bearer token for waking a sleeping model service (`POST /services/{slug}/start`). Without it ready services still work. |
| `MPA_OLLAMA_CHAT_MODEL` | `qwen3.8-unsloth:27b-q8_0` | Default chat model. |
| `MPA_OLLAMA_NUM_CTX` | `16384` | Context window for Ollama models. |
| `MPA_OLLAMA_KEEP_ALIVE` | `30m` | How long Ollama keeps a model loaded. |
| `MPA_EMBED_MODEL` | `qwen3-embedding:4b` | Default embedding model of a node without its own. |
| `MPA_EMBED_NUM_CTX` | `8192` | Input context per embedding request. |
| `MPA_RERANKER_MODEL` | `qwen3-reranker-8b` | Text reranker of a pipeline that names none, and of the citation highlight; taken only where `MPA_OPENAI_COMPAT_MODELS` serves it; empty = none. |
| `MPA_RERANK_WEAK_SCORE` | `0.15` | Below this best reranker score a search tells the agent that no hit clearly answers. |
| `MPA_META_MODEL` | `qwen3.8-unsloth:27b-q8_0` | Initial metadata-extraction model of the first configuration. |
| `MPA_META_NUM_CTX` | `16384` | Context for metadata extraction. |
| `MPA_VLM_MODEL` | `qwen3.6:35b-a3b` | Initial vision model of the first configuration. |
| `MPA_LLM_TIMEOUT` | `300` | Seconds per model request. |
| `MPA_LLM_KALTSTART_BUDGET` | `480` | Seconds a cold start of a model service may take. |
| `MPA_LLM_AWAKE_TTL` | `60` | Seconds a service counts as awake after a successful check. |
| `MPA_LLM_LOOP_RETRIES` | `2` | Retries with another seed when a model call is caught repeating itself. |
| `MPA_TOKENIZE_TIMEOUT_S` | `2` | Timeout of a token count at the engine. |
| `MPA_BATCH_LANES` | empty | Per-process lanes for request classes from priority 5 up (evaluation, batch). |
| `MPA_BATCH_NIGHT_HOURS` | `20-6` | Hours in which the batch lanes use their night limits. |
| `MPA_WHISPER_BASE` | empty | Speech-to-text service for dictation; empty switches dictation off. |
| `MPA_WHISPER_API` | `whisper.cpp` | Wire format: `whisper.cpp` (`POST {base}/inference`) or `openai` (`POST {base}/audio/transcriptions`). |
| `MPA_WHISPER_MODEL` | `whisper-large-v3-turbo` | Model name for the `openai` format. |
| `MPA_WHISPER_API_KEY` | empty | Bearer token for the `openai` format, where the service asks for one. |
| `MPA_WHISPER_LANG` | `de` | Spoken language; `auto` lets the model detect it. |
| `MPA_WHISPER_TIMEOUT` | `120` | Seconds per transcription. |

Dictation is the microphone in every prose field: the composers, the searches and the feedback
dialog. A WhisperX server with an OpenAI-compatible front is configured as `MPA_WHISPER_API=openai`,
`MPA_WHISPER_BASE` up to and including `/v1` (the backend appends `/audio/transcriptions`) and
`MPA_WHISPER_MODEL` as the server names its model; in the chart this is `backend.speech`.

Model names in the defaults are examples of configurable components; a deployment maps its own
names in `MPA_OPENAI_COMPAT_MODELS`. Names ending in `-cloud` / `:cloud` are always refused.

## Scheduler and parallelism

| Variable | Default | Meaning |
|---|---|---|
| `MPA_SCHEDULER_WORKERS` | `1` | Slices running side by side. A good value is one per model service plus the CPU slots for the core and each plugin. |
| `MPA_SCHEDULER_CPU_SLOTS` | `1` | Slots for steps without a model, for the core and again for each plugin (every plugin is a resource of its own). |
| `MPA_SCHEDULER_STEP_SLICES` | `1` | Slices of one step at once, for a kind that works item by item (every plugin kind); each holds its own files. `1` = one writer per step. Per step, i.e. per run: two pipelines sharing a node's fingerprint each have this many, while the file leases stay shared. |
| `MPA_BACKLOG_SWEEP_THREADS` | `2` | Threads the backlog sweeps on (after a restart, a new statement, the daily audit), one step each, each with a database connection. More buy throughput across steps, not a faster chunk. |
| `MPA_SCHEDULER_MODELS` | empty | If set, only steps on these models are scheduled; others wait as paused. |
| `MPA_SCHEDULER_RESOURCE_GROUPS` | `{}` | JSON `{"model": "group"}`: models that share one GPU resource. |
| `MPA_SCHEDULER_SERVICE_SLICES` | `{}` | JSON `{"service or group": n}`: slices a model service takes at once; every service not named takes one. For a pooling service (embeddings), whose engine batches the calls of several slices. |
| `MPA_SCHEDULER_FAIRNESS_SECONDS` | `0` | Model steps not served for this long get a turn at the next slice boundary; `0` = off. |
| `MPA_STEP_PARALLELISM` | `{}` | JSON `{"kind": threads}` per step kind inside one slice; `"*"` for every kind not named. |
| `MPA_STEP_BATCH_SIZES` | `{}` | JSON `{"kind": items}`: items per slice for a step kind. |
| `MPA_STEP_PRIORITIES` | `{}` | JSON `{"kind": factor}`: weight of a step kind in candidate scoring. |
| `MPA_PRIORITY_FILE_IDS` | empty | Comma-separated file ids whose open work goes first. |
| `MPA_BULK_COUNT_KINDS` | empty | Step kinds whose global counts use the database's fast estimate. |
| `MPA_EMBED_BATCH_SIZE` | `16` | Texts per embedding request. |
| `MPA_EMBED_PREFETCH` | `1` | Embedding batches prepared ahead. |

The width of a model step should follow the capacity of its engine (for example the number of
concurrent sequences a vLLM service accepts), not caution. A plugin's own work is another matter:
it is Python behind one GIL (and PDFium behind one lock), so a plugin pod computes about one core
however wide its slices are. Its throughput is pods × slices (`replicas`,
`MPA_SCHEDULER_CPU_SLOTS`, `MPA_SCHEDULER_STEP_SLICES`); its width buys only what leaves the
GIL — a model call, a Tesseract process, a transfer — and costs memory per thread. The chart's
`values.yaml` carries a worked example.

## Plugins and directory agents

| Variable | Default | Meaning |
|---|---|---|
| `MPA_PLUGINS` | empty | The plugin inventory: `id=http://service:port,…`. Nothing is registered at runtime. |
| `MPA_PLUGIN_SECRETS` | empty | `id=secret,…`: the shared secret per plugin (and per directory-agent id). |
| `MPA_PLUGIN_MANIFEST_TIMEOUT` | `5` | Seconds a start waits for a plugin's manifest. |
| `MPA_PLUGIN_TIMEOUT` | `300` | Seconds a plugin may stay **silent** during a call. Every progress line resets it; it is not a budget for the work. |
| `MPA_PLUGIN_STALL` | `3600` | Seconds a slice may go without **moving**: no item settled and no count advanced. A note that the plugin is waiting or computing keeps the socket open but does not move the slice. Past it the slice is cut, and laid at the items that were computing (`0` = off). |
| `MPA_PLUGIN_DRAW_TIMEOUT` | `60` | The same for a picture the browser asked for. |
| `MPA_PLUGIN_UI_NOCACHE` | empty | Serve plugin browser modules uncached (development only; set by `uv run dev`). |
| `MPA_CONNECT_ALLOW_UNSECURED` | `0` | Accept a directory agent without a configured secret (tests only). |
| `MPA_CONNECT_TIMEOUT` | `60` | Seconds to wait for a directory agent's answer. |
| `MPA_CONNECT_READ_TIMEOUT` | `600` | Seconds one byte transfer from an agent may take in total. |
| `MPA_CONNECT_STREAM_WINDOW` | `8` | Frames (1 MB each) an agent may send ahead of the reader of one transfer; the core grants more as the reader takes them, so a slow reader holds back only its own file. |
| `MPA_CONNECT_EVENT_BACKLOG` | `256` | Reports from an agent (listing frames, changes) queued before the socket stops reading. |
| `MPA_CONNECT_KEEPALIVE` | `20` | Seconds an agent may say nothing while the core reads before it is asked; as long again without an answer closes the socket. Silence does not count while the core holds the socket (a full report backlog); uvicorn sends no pings of its own (`UVICORN_WS_PING_INTERVAL=0`). |

## Sign-in and accounts

| Variable | Default | Meaning |
|---|---|---|
| `MPA_AUTH_LOCAL` | `1` | Sign-in with local accounts. |
| `MPA_AUTH_NONE` | `0` | No sign-in at all: every request is the one account `MPA_AUTH_ADMIN_USER` names. Only for a single-box, air-gapped appliance whose own operating-system login is the access gate — see [Access and sign-in](access-and-auth.md). |
| `MPA_AUTH_DIRECTORY` | `0` | Sign-in with directory accounts. |
| `MPA_AUTH_PEPPER` | empty | Server-side pepper mixed into every password hash. Set as a secret; changing it invalidates all passwords. |
| `MPA_AUTH_PBKDF2_ROUNDS` | `600000` | PBKDF2 iterations. |
| `MPA_AUTH_SESSION_DAYS` | `30` | Lifetime of a session. |
| `MPA_AUTH_COOKIE_NAME` | `mpa_session` | Name of the session cookie. |
| `MPA_AUTH_COOKIE_SECURE` | `0` | `Secure` flag; `1` behind TLS. |
| `MPA_AUTH_ALLOW_REGISTRATION` | `0` | Self-registration. The first account of an empty instance may always register. |
| `MPA_AUTH_ADMIN_USER` | `admin` | Admin created at start-up if `MPA_AUTH_ADMIN_PASSWORD` is set and the account does not exist. |
| `MPA_AUTH_ADMIN_PASSWORD` | empty | Its password. |
| `MPA_AUTH_ALLOW_WEAK_ADMIN` | `0` | Allow that admin a password under eight characters (local development). |

### Directory (LDAP / Active Directory)

| Variable | Default | Meaning |
|---|---|---|
| `MPA_DIRECTORY_URLS` | empty | Servers, tried in order: `ldaps://dc1.example.org:636,…`. |
| `MPA_DIRECTORY_START_TLS` | `0` | Upgrade an `ldap://` connection with StartTLS before binding. |
| `MPA_DIRECTORY_ALLOW_PLAIN` | `0` | Allow plain `ldap://` without StartTLS (test directories only). |
| `MPA_DIRECTORY_CA_FILE` | empty | PEM file of the CA that signs the server certificates; empty = system CAs. |
| `MPA_DIRECTORY_TLS_VERIFY` | `1` | Check the server certificate. |
| `MPA_DIRECTORY_BIND` | empty | How a typed name becomes the bind identity: `{login}@example.org`, `EXAMPLE\{login}` or a DN template. |
| `MPA_DIRECTORY_BASE_DN` | empty | Where a person's entry is searched. |
| `MPA_DIRECTORY_GROUP_BASE_DN` | empty (= base DN) | Where directory groups are searched; one OU keeps technical groups out. |
| `MPA_DIRECTORY_USER_FILTER` | AD user filter | Filter for the person's entry. |
| `MPA_DIRECTORY_GROUP_FILTER` | AD nested-group filter | Filter for the groups a person is in. |
| `MPA_DIRECTORY_LOGIN_ATTR` | `sAMAccountName` | Attribute holding the login. |
| `MPA_DIRECTORY_NAME_ATTR` | `displayName` | Attribute holding the display name. |
| `MPA_DIRECTORY_ID_ATTR` | `objectGUID` | Stable id of a person. |
| `MPA_DIRECTORY_GROUP_ID_ATTR` | `objectGUID` | Stable id of a group. |
| `MPA_DIRECTORY_GROUP_NAME_ATTR` | `cn` | Name of a group. |
| `MPA_DIRECTORY_MAX_GROUPS` | `1000` | Most groups read per sign-in. |
| `MPA_DIRECTORY_TIMEOUT_S` | `10` | Network timeout. |
| `MPA_DIRECTORY_LABEL` | empty | Label of the directory tab on the sign-in card. |
| `MPA_DIRECTORY_SESSION_HOURS` | session days × 24 | Lifetime of a directory session. |
| `MPA_DIRECTORY_ADMIN_LOGINS` | empty | Logins that become global admins when they sign in. |

## Mail

| Variable | Default | Meaning |
|---|---|---|
| `MPA_MAIL_NEW_ACCOUNTS` | `0` | Announce new accounts that are in no group. |
| `MPA_MAIL_NEW_ACCOUNTS_TO` | empty | Recipients, comma-separated. |
| `MPA_MAIL_NEW_ACCOUNTS_ON` | `directory,register` | Which ways in count. |
| `MPA_MAIL_NEW_ACCOUNTS_DIGEST_S` | `60` | Seconds to collect after the first new account before one mail goes; `0` = at once. |
| `MPA_MAIL_HOST` | empty | SMTP relay. |
| `MPA_MAIL_PORT` | `587` | Relay port. |
| `MPA_MAIL_SECURITY` | `starttls` | `starttls`, `tls` or `none` (`none` only without a login). |
| `MPA_MAIL_USER`, `MPA_MAIL_PASSWORD` | empty | Relay login. |
| `MPA_MAIL_CA_FILE` | empty | CA for the relay's certificate. |
| `MPA_MAIL_TLS_VERIFY` | `1` | Check the relay's certificate. |
| `MPA_MAIL_TIMEOUT_S` | `10` | Network timeout. |
| `MPA_MAIL_FROM` | empty | Sender address. |
| `MPA_MAIL_FROM_NAME` | `MPA-Corpus` | Sender name. |
| `MPA_MAIL_LANG` | `de` | Language of the mail (`de` or `en-US`). |

## Research agent

| Variable | Default | Meaning |
|---|---|---|
| `MPA_AGENT_MODEL` | `MPA_OLLAMA_CHAT_MODEL` | Model of the lead agent. |
| `MPA_AGENT_THINK` | `1` | Reasoning on. |
| `MPA_AGENT_MAX_STEPS` | `60` | Runaway guard: rounds per turn before the agent must answer; not an effort budget. |
| `MPA_AGENT_STALLED_ROUNDS` | `2` | Rounds in which every tool call repeats an earlier one before the turn answers. |
| `MPA_AGENT_NUM_PREDICT` | `3000` | Output budget per round. |
| `MPA_AGENT_NUM_PREDICT_THINK` | twice the above | Output budget per round with reasoning. |
| `MPA_AGENT_ROUND_PREDICT_MIN` | `768` | Smallest output budget window fitting may leave. |
| `MPA_AGENT_WINDOW_MARGIN_TOKENS` | `256` | Safety margin under the window. |
| `MPA_AGENT_WINDOW_CHARS_PER_TOKEN` | `3` | Fallback estimate when the engine cannot count. |
| `MPA_AGENT_CONTEXT_FULL` | `0.97` | Share of the window at which a round counts as having filled it. |
| `MPA_AGENT_COMPACT_TRIGGER` | `0.7` | Compaction starts at this share of the window … |
| `MPA_AGENT_COMPACT_TARGET` | `0.5` | … and shortens to this share. |
| `MPA_AGENT_COMPACT_KEEP_ROUNDS` | `2` | Most recent rounds kept verbatim. |
| `MPA_STAND_MODEL` | empty (= narrator model) | Model that keeps the Stand. |
| `MPA_STAND_TOKENS` | `1500` | Size of a Stand. |
| `MPA_STAND_RESULT_CHARS` | `6000` | Characters of a tool result the Stand reads. |
| `MPA_STAND_INPUT_CHARS` | `30000` | Input cap of one fold. |
| `MPA_STAND_HISTORY` | `4` | Folds kept. |
| `MPA_STAND_WAIT_S` | `5` | How long compaction waits for a running fold. |
| `MPA_CHAT_REBUILD_STAND_RATIO` | `0.4` | A reopened chat above this share of the window continues from a Stand … |
| `MPA_CHAT_REBUILD_KEEP_TURNS` | `4` | … keeping this many messages verbatim. |
| `MPA_MEMORY_LIST_MAX` | `40` | Newest working-memory notes listed to the lead. |
| `MPA_VERIFY` | `1` | Verify answers. |
| `MPA_VERIFY_MODEL` | empty (= Stand model) | Verifier model. |
| `MPA_VERIFY_BUDGET_S` | `90` | Time budget of one verification. |
| `MPA_VERIFY_TIMEOUT_S` | `20` | Timeout per claim. |
| `MPA_VERIFY_CONCURRENCY` | `3` | Claims checked in parallel. |
| `MPA_VERIFY_MAX_CLAIMS` | `24` | Most claims checked per answer. |
| `MPA_VERIFY_PAGE_CHARS` | `6000` | Page text shown per claim. |
| `MPA_VERIFY_NUM_PREDICT` | `120` | Output budget of a verdict. |
| `MPA_VERIFY_MEND_BUDGET_S` | `45` | Time budget for mending unsupported sentences. |
| `MPA_VERIFY_REPAIR_ROUNDS` | `1` | Mending passes per turn. |
| `MPA_LEDGER` | `1` | Keep the progress ledger. |
| `MPA_LEDGER_MODEL` | empty (= Stand model) | Ledger model. |
| `MPA_LEDGER_NUM_PREDICT` | `96` | Output budget of a ledger line. |
| `MPA_LEDGER_TIMEOUT_S` | `10` | Timeout of a ledger call. |
| `MPA_LEDGER_STALL_ROUNDS` | `2` | Dry rounds before the lead is told to re-plan. |
| `MPA_LEDGER_FORCE_ROUNDS` | `4` | Dry rounds before the turn must answer. |

## Swarm

| Variable | Default | Meaning |
|---|---|---|
| `MPA_SUBAGENT_MODEL` | empty (= lead model) | Worker model; never taken if external. |
| `MPA_SUBAGENT_NUM_PREDICT` | `2500` | Output budget of a worker round. |
| `MPA_SUBAGENT_DIGEST_CHARS` | `4500` | Above this a worker's answer is condensed once for the lead; `0` = off. |
| `MPA_SUBAGENT_MEMORY_NOTES` | `12` | Notes a worker gets from working memory … |
| `MPA_SUBAGENT_MEMORY_CHARS` | `6000` | … within this many characters. |
| `MPA_SWARM_WORKER_THINK` | `0` | Workers reason. |
| `MPA_SWARM_WORKER_MAX_STEPS` | `8` | Step budget of workers nobody watches (evaluation, batch); a partial result at it. |
| `MPA_SWARM_LIVE_MAX_STEPS` | `60` | Runaway guard of a worker of live research; at it the worker writes its answer. |
| `MPA_SWARM_MAX_ACTIVE` | `2` | Swarms running at once; more wait. |
| `MPA_SWARM_CONCURRENCY_COMPAT` | `6` | Parallel workers on an OpenAI-compatible engine. |
| `MPA_SWARM_CONCURRENCY_OLLAMA` | `1` | Parallel workers on Ollama. |
| `MPA_SWARM_FANOUT_MIN`, `MPA_SWARM_FANOUT_MAX` | `3`, `6` | Directions the `delegate` tool suggests to the lead (not a cap). |
| `MPA_SWARM_FINISH_WAIT_S` | `120` | How long a continuation waits for an abandoned swarm to settle. |
| `MPA_SWARM_REPORT_EVERY` | `4` | Workers of live research report every this many steps. |
| `MPA_SWARM_REPORT_CHARS` | `900` | Size of a report. |
| `MPA_SWARM_REPORT_KEEP_RESULTS` | `2` | Newest tool results kept whole after a report; older ones become stubs. |
| `MPA_SWARM_STALL_STEPS` | `4` | Calls without anything new before a worker writes its answer. |
| `MPA_SWARM_CHECKIN_STEPS` | `12` | Steps between the times a worker takes stock (its Stand on the page). |
| `MPA_SWARM_CHECKIN_CHARS` | `600` | Size of a Stand. |
| `MPA_SWARM_FOLD` | `1` | Fold a worker's history into its Stand when it takes stock … |
| `MPA_SWARM_FOLD_KEEP_ROUNDS` | `2` | … keeping this many rounds. |
| `MPA_SWARM_BOARD` | `1` | The board. |
| `MPA_SWARM_NOTE_CHARS` | `1200` | Size of a board note. |
| `MPA_SWARM_NOTE_FINDS` | `12` | Places per board note. |
| `MPA_SWARM_BOARD_DIGEST_CHARS` | `2000` | Board digest under the workers' digests. |
| `MPA_SWARM_OUTCOME_HITS` | `12` | Hits per tool-call outcome sent to the page. |
| `MPA_SWARM_OUTCOME_TEXT_CHARS` | `700` | Text of an outcome without hits. |
| `MPA_SWARM_THOUGHT_CHARS` | `4000` | A worker's own words sent to the page. |
| `MPA_SWARM_ANSWER_CHARS` | `16000` | A finished worker's answer sent to the page. |
| `MPA_SWARM_NARRATOR_MODEL` | `qwen3:8b` | Narrator of the swarm head; empty = off. |
| `MPA_SWARM_NARRATOR_OVERVIEW_S` | `10` | Seconds between narrator overviews. |
| `MPA_DELEGATE_RESULT_SHARE` | `0.35` | Share of the lead's window for a `delegate` result. |
| `MPA_DELEGATE_RESULT_MIN_TOKENS` | `3000` | Its floor. |
| `MPA_DELEGATE_WORKER_MIN_CHARS` | `800` | Floor per worker inside it. |
| `MPA_EVAL_POLL_S` | `3` | Poll interval of the evaluation worker. |
| `MPA_EVAL_ITEM_BUDGET_S` | `900` | Time budget per evaluation question. |
| `MPA_EVAL_FINALIZE_BUDGET_S` | `300` | Time budget for the final answer of an evaluation question. |

## Plugins and helpers (their own processes)

These are read by the plugin services built on `mpa_plugin_sdk`, not by the backend.

| Variable | Default | Read by | Meaning |
|---|---|---|---|
| `MPA_HOST` | empty | every plugin | Where the backend serves content back to the plugin. |
| `MPA_PLUGIN_SECRET` | empty | every plugin, directory agent | The plugin's shared secret. |
| `MPA_PLUGIN_PARALLEL` | `4` | SDK | Default width of a slice inside a plugin. |
| `MPA_PLUGIN_FETCH_TIMEOUT` | `60` | SDK | Seconds a read from the core may stay silent before the transfer is given up (per read, not per file); the slice goes back uncharged. |
| `MPA_PLUGIN_PROGRESS_S` | `15` | SDK | Interval of progress lines while waiting at a core door. |
| `MPA_PLUGIN_FETCH_MAX_MB` | `2048` | SDK | Largest file a plugin fetches into memory; a larger one is the item's error, said from the announced size before the body is read. A transfer cut short resumes from the byte it reached (`Range`). `0` = no limit. |
| `MPA_PLUGIN_SPOOL_MB` | `8192` | SDK | Disk the files a plugin reads from disk (`fetch_path`) may keep while no step holds them; past it the least recently used go. A file a step holds is never taken away. |
| `MPA_PLUGIN_SPOOL_DIR` | system temp directory | SDK | Where those files go. Must be on disk: in Compose `/tmp` is memory, so the PDF plugin gets a volume at `/scratch`. |
| `MPA_PLUGIN_DERIVED_CACHE_MB` | `256` | SDK | In-process cache of derived whole-file forms; `0` disables. |
| `MPA_OFFICE_PARSE_MB` | `512` | Office plugin | Source bytes one process parses at once; a parse holds about 3.5 times its file as objects until it ends, so this bounds a pod's memory. A larger file waits until it is alone. |
| `MPA_PDF_RENDER_SEATS` | `8` | PDF plugin | Rendered pages one process holds at once; each is about 0.3 GiB at reading resolution, so this bounds a pod's memory. |
| `MPA_PDF_OVERLAY_MB` | `4096` | PDF plugin | Bytes of originals whose searchable copies one process puts together at once; pypdf holds about the original's size while it does (2.1 GB for a 2 GB scan). Recognising the pages before waits for nothing. A larger file is put together alone. |
| `MPA_PDF_OCR_SEATS` | `4` | PDF plugin | Tesseract processes at once. |
| `MPA_HELPER_<NAME>` | empty | plugins with helpers | Address of a helper service (for example `MPA_HELPER_CONVERT`). |
| `MPA_HELPER_PARALLEL` | `2` | helper | Concurrent jobs of a helper. |
| `MPA_HELPER_MAX_BYTES` | 256 MiB | helper | Largest input accepted. |
| `MPA_CONVERT_TIMEOUT_S` | `120` | office converter | Timeout of one conversion. |
| `MPA_CONVERT_MEMORY_MB` | `16384` | office converter | Address-space limit of one conversion. |
| `MPA_CONVERT_OUTPUT_MB` | `512` | office converter | Largest output file. |
| `MPA_CONVERT_SOFFICE` | from `PATH` | office converter | Path of the `soffice` binary. |
| `MPA_TESSERACT_DIR` | empty | PDF plugin | Directory of the Tesseract binary and data, if not on `PATH`. |
| `MPA_PADDLE_PARSER_URL` | empty | PDF plugin | Layout parser service used by the PaddleOCR-VL step. |

## Build and development tools

| Variable | Where | Meaning |
|---|---|---|
| `MPA_BASE_PATH` | gateway image build, Vite | Base path of the bundle (see [Frontend](./frontend#base-path)). |
| `MPA_API_UPSTREAM` | gateway image | Where nginx forwards `/api`. |
| `MPA_API_TARGET` | Vite dev server | Where `npm run dev` proxies `/api` (default `http://127.0.0.1:8040`). |
