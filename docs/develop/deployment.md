# Deployment

MPA-Corpus is delivered in two ways, from the same images. On a cluster, the Helm chart
`deploy/helm/mpa-corpus`: one release in one namespace holds the whole tool — gateway, backend,
plugins, helpers, database and object storage — behind a network policy that denies everything not
explicitly listed. On a single machine, Docker Compose (`deploy/compose`, see
[below](#docker-compose-one-machine)). The model services are part of neither; the tool reaches
them through a GPU orchestrator's proxy or at their own addresses.

## Topology

```text
browser ──> gateway (nginx: UI bundle + /api proxy)          dir-agent ──> gateway, agent port
                │                                                              │ (/api/connect/ only)
                v                                                              v
             backend (/api; scheduler and analysis in the process) <───────────┘
                ├──> postgres   (Postgres 18 + pg_textsearch: index, BM25, vectors, agent checkpoints)
                ├──> rustfs     (S3-compatible: the original files)
                ├──> pdf / image / office / plaintext plugin   (one service each)
                │        office ──> convert helper (LibreOffice, no network)
                └──> model proxy (every model call; OpenAI-compatible services and Ollama)
```

| Component | Image | Port | Notes |
|---|---|---|---|
| Gateway | `deploy/Dockerfile.gateway` | 8080 (UI), 8081 (agents) | nginx-unprivileged serving the Vite build and proxying `/api` (`MPA_API_UPSTREAM`). |
| Backend | `deploy/Dockerfile.backend` | 8040 | FastAPI under uvicorn. Exactly **one** replica: the scheduler runs in-process and open work carries no lease. |
| PDF plugin | `deploy/Dockerfile.pdf-plugin` | 8091 | Includes its browser module and Tesseract; PDFium comes inside the pypdfium2 wheel. |
| Image plugin | `deploy/Dockerfile.image-plugin` | 8092 | Pillow and resvg; Liberation and DejaVu fonts for the text in an SVG. |
| Office plugin | `deploy/Dockerfile.office-plugin` | 8093 | |
| Office converter (helper) | `deploy/Dockerfile.office-convert` | 8094 | LibreOffice; reachable only from the office plugin, reaches nobody. |
| Plain text plugin | `deploy/Dockerfile.plaintext-plugin` | 8095 | Standard library only; holds a file whole while dividing it (limit 2 GiB). |
| Postgres | `deploy/Dockerfile.postgres` | 5432 | The official Postgres 18 image (pinned digest) with `pg_textsearch` built in. Optional; bring your own with `postgres.enabled: false` — it needs `pg_textsearch` preloaded, `pg_trgm` and `unaccent`, or the full-text search stays off. |
| Object storage | `rustfs/rustfs` (pinned digest) | 9000 | Optional; bring your own S3 with `rustfs.enabled: false`. |

Each plugin is a service of its own with its own image and address, exactly as a third-party
plugin would be. There is no shortcut for first-party plugins.

## Building the images

The images are built from the repository root with the Dockerfiles under `deploy/`, by
`scripts/release-images.sh` (`build <tag>` builds and checks them on the local Docker daemon;
nothing is pushed without `--push`).

A release is a git tag `v<major>.<minor>.<patch>` (optionally `-rc.1` and the like) on `main`.
The tag is the only place the version is written: `.github/workflows/release.yml` builds the
eight images for linux/amd64 and linux/arm64, publishes them as
`ghcr.io/<owner>/<repo>/mpa-<image>:v1.2.3` (and `:latest` for a release without a suffix),
and publishes the chart beside them as `oci://ghcr.io/<owner>/<repo>/charts/mpa-corpus`,
version `1.2.3`, with that registry and the eight digests written into its values. The published
chart therefore deploys exactly the builds released with it, even if a tag is moved later.
The GitHub release of the tag carries the [directory agent](dir-agent.md), built for Linux
(x86_64 and aarch64, linked statically), Windows (x86_64) and macOS (Apple silicon and Intel),
with a `SHA256SUMS` file; a tag with a suffix makes a prerelease.
`.github/workflows/check.yml` runs the test suites on every push to `main`, and a tag whose
commit is not on `main` is refused.

The gateway image is built for one base path (build argument `MPA_BASE_PATH`, see below); the
published one serves at the root.

## Installing

```bash
helm upgrade --install mpa oci://ghcr.io/<owner>/<repo>/charts/mpa-corpus --version 1.2.3 \
  --namespace mpa-corpus --create-namespace \
  -f my-cluster.values.yaml
```

GHCR packages start private: make them public, or give the cluster a pull secret with a token
that has `read:packages` (`image.pullSecrets`). From a checkout instead of the published chart,
`deploy/helm/mpa-corpus` with `--set image.registry=ghcr.io/<owner>/<repo>` and
`--set image.tag=v1.2.3` deploys the same images by tag. A per-image `digest` (e.g.
`backend.image.digest`) pins one image to a build of its own.

`my-cluster.values.yaml` holds what is specific to your cluster: registry, node placement,
storage class, service types, the model proxy and its namespace, egress peers. The chart's
`values.yaml` explains every key.

**Secrets.** Without `secrets.existingSecret` the chart creates `<release>-mpa-corpus-secrets`
and generates on first install whatever is missing: Postgres and S3 credentials, the import
token, the password pepper, the admin password and one secret per plugin. An upgrade keeps every
value; an uninstall deletes neither the secret nor the volumes (`helm.sh/resource-policy: keep`).
The admin password is printed in `NOTES.txt` after install.

## Values structure

| Key | Contents |
|---|---|
| `basePath`, `publicUrl` | Path behind a shared proxy; public address for links in mail. |
| `image.registry`, `image.pullSecrets` | Where images come from. Every image is `<registry>/<repository>@<digest>` (or `:<tag>`). |
| `secrets` | `existingSecret`, or values the chart generates. |
| `backend` | Image, resources, persistence of `/app/data`, `auth` (local, directory), `speech` (dictation), `mail`, `config` (plain `MPA_*` settings), `extraEnv`, probes, `waitForDependencies`. |
| `llm` | `proxyUrl` of the model proxy (site-specific) and `controlToken` (secret with the token for waking services). |
| `plugins.<id>` | One entry per plugin: image, port, `replicas`, resources, `env`, `egress`, and `helpers.<name>` (likewise with `replicas`) for helper services. The key is the plugin id the backend registers. |
| `gateway`, `ingress` | Gateway replicas and service; an optional Ingress. |
| `syncAgents` | The door for directory agents (see below). |
| `postgres`, `externalDatabase`, `rustfs`, `s3` | Bundled or external storage; `postgres.shmSize` sizes the database's `/dev/shm`. |
| `networkPolicy` | The shield (see below). |

`backend.config` is where application tuning goes — model mapping, scheduler width, step
parallelism. The [Configuration](./configuration) page lists every variable. Keys the chart wires
itself (database, blobs, plugins, auth, model proxy) are not set there.

The backend waits for every counterpart before it starts (`waitForDependencies`): it asks each
plugin for its manifest once, at start, and a backend that comes up a second early runs without
that plugin's steps.

## Model services

The chart does not deploy models. It expects a model proxy that the backend reaches at
`llm.proxyUrl` and that serves:

| Route | Purpose |
|---|---|
| `/proxy/<slug>/v1/chat/completions`, `/v1/embeddings`, `/v1/rerank` | OpenAI-compatible services (for example vLLM) for chat, vision, embeddings, reranking, OCR. |
| `/proxy/<slug>/tokenize` | Token counting at the engine (used for context management). |
| `/proxy/ollama/api/*` | Native Ollama, for model names not mapped to a service. |
| `POST /services/<slug>/start` (with `Authorization: Bearer`) | Waking a service scaled to zero. |

`MPA_OPENAI_COMPAT_MODELS` in `backend.config` maps every model name a pipeline or the agent uses
to a service slug (`name=slug,…`); `MPA_OPENAI_COMPAT_NUM_CTX` declares each service's window.
Requests carry `X-Vllm-Priority` so interactive chat is served before swarm, demand, evaluation
and batch work (see [Research agent](./research-agent#request-priorities)).

Any OpenAI-compatible server will do as long as the routes above exist; model names in the
example values (Qwen, PaddleOCR-VL, a Qwen3 embedding and reranker) are examples, not
requirements. No model name that resolves to an external service is accepted.

### Without an orchestrator

The orchestrator is optional. `MPA_OPENAI_COMPAT_ENDPOINTS` gives a service an address of its own
(`service=http://host:port/v1,…`); the model names still map to service names through
`MPA_OPENAI_COMPAT_MODELS`, so batch lanes, capabilities and warnings keep one key per engine. A
service with its own address:

- is never woken. Nothing in the tool can start it, so a call waits for it up to
  `MPA_LLM_KALTSTART_BUDGET` and otherwise fails as an environment problem of its slice;
- is ready when `GET /v1/models` answers. That answer also says which names it serves, so a step
  whose model the engine serves under another name is red on its card (`model_not_served`)
  instead of failing item by item;
- has its token count asked at `/tokenize` beside its `/v1`.

An empty `MPA_OLLAMA_BASE` means there is no Ollama: a model mapped to no service is refused with
a sentence, and the catalog lists only the mapped services. `MPA_GPU_ORCHESTRATOR_URL` names an
orchestrator explicitly; by default it is the root of an `MPA_OLLAMA_BASE` that runs through its
`/proxy/`. In the chart, an empty `llm.proxyUrl` sets no orchestrator and no Ollama; put the
endpoints in `backend.config` and the engines in `networkPolicy.llmProxy`.

What a service can do (chat, vision, tools, thinking, embedding, rerank) is declared, because
`/v1/models` does not say. The house services are named in the code; any other service is taken
as a chat model unless `MPA_OPENAI_COMPAT_CAPS` says otherwise
(`service=completion+vision+tools+thinking,embed=embedding,rerank=rerank`).

The pickers read one catalogue (`GET /api/models`), cut by capability into language models
(`completion`), vision models (`completion` and `vision`) and embedders; a reranker is in none.
What each list then offers is the installation's choice, not the deployment's: the setting
`model_offer` (`backend.data.model_offer`, `GET`/`PUT /api/admin/model-offer`), kept by the global
admin under **Users and groups → Installation**. A list it does not name offers everything that
qualifies; a named list offers only its names, and `withheld` tells the pipeline editor which
hidden names the catalogue still holds.

**Design rationale.** A model store behind the orchestrator is shared with other tools and holds
OCR, extraction and code models nobody here talks to. No environment variable could narrow it:
an empty `MPA_OLLAMA_BASE` switches Ollama off altogether, and pruning the store takes the models
from the other tools too. So the choice sits with the installation, beside the model tags. It
only narrows what is offered, never what runs: a step that names a hidden model keeps computing,
and nothing is recomputed when the offer changes.

The engine has to offer more than chat completions:

| Feature | Needed for | vLLM |
|---|---|---|
| Tool calling | the research agent | `--enable-auto-tool-choice --tool-call-parser <parser>` |
| `reasoning_content` | the thinking shown beside an answer | `--reasoning-parser <parser>` |
| `/v1/embeddings` | every vector | an embedding model (pooling runner) |
| `/v1/rerank` | the ranking of search hits (optional) | a reranker model |
| `/tokenize` | exact context measurement (otherwise estimated) | built in |
| `X-Vllm-Priority` | interactive before batch on a shared engine | `--scheduling-policy priority` |
| `--served-model-name` | must equal the name in `MPA_OPENAI_COMPAT_MODELS` | — |

## Serving under a path

When the tool shares a host with other applications (`https://apps.example.org/mpa-corpus/`),
the path is named in two places, and both must agree:

1. The gateway image is **built** for it: build argument `MPA_BASE_PATH=/mpa-corpus/`, which
   becomes Vite's `base`. Every asset URL and the import map carry it; the page places every
   `/api/...` under it (`js/app/src/lib/apiBase.ts`).
2. The release sets `basePath: /mpa-corpus`; the backend scopes the session cookie to that path
   so the browser does not send it to the neighbours.

The proxy in front **strips** the path before forwarding to the gateway: nginx in the gateway
keeps answering at its root (`/`, `/assets/`, `/api/`). Empty in both places means the root.

## Sign-in through a directory

`backend.auth.local` and `backend.auth.directory.enabled` switch the two ways in. For a directory
whose certificates are issued by an internal CA:

1. Store the CA certificate (PEM) as a secret, e.g.
   `kubectl create secret generic mpa-directory-ca --from-file=ca.crt=ca.pem`.
2. Fill `backend.auth.directory` (servers, bind pattern, base DNs, label) and add an egress rule
   for the directory servers (port 636) under `networkPolicy.backend.egress`.

See [Access and sign-in](./access-and-auth) for how directory accounts work.

## The network shield

`networkPolicy.enabled` (default on) places a deny-all policy over every pod of the release.
Open is only what is listed:

| Pod | Ingress | Egress |
|---|---|---|
| gateway | UI port from `networkPolicy.ingress.from` (empty = any); agent port from `syncAgents.from` (empty = nobody) | backend |
| backend | gateway, plugins | postgres, rustfs, plugins, model proxy (`networkPolicy.llmProxy`), `networkPolicy.backend.egress` |
| plugin | backend | backend, `plugins.<id>.egress` |
| helper | its own plugin | nothing, not even DNS |
| postgres, rustfs | backend | nothing |
| all except helpers | — | DNS |

The chart opens nothing by itself: an external database, a tracing server, a dictation service,
a mail relay or directory servers are added to `networkPolicy.backend.egress`. The policies are
`networking.k8s.io/v1` and only take effect if the CNI enforces them.

Guard: `test_the_release_is_shielded.py` renders the chart and checks the policies (skipped
without `helm`).

## Pod hardening

Own images run as non-root (backend and plugins UID 10001, gateway 101 on
`nginx-unprivileged`), with a read-only root filesystem (writable: `/tmp`, and `/app/data` for the
backend), no capabilities, no privilege escalation, `RuntimeDefault` seccomp and no
ServiceAccount token. Postgres and rustfs run non-root without capabilities but with a writable
root, which their entrypoints need.

## Memory

Every Python image sets `MALLOC_ARENA_MAX=2`. glibc gives a thread that allocates while another
does an arena of its own, up to eight per core the machine shows, and an arena keeps what it has
held. A container sees every core of its node, and a plugin opens a fresh thread pool for every
slice, so on a many-core node the PDF plugin's page buffers spread over hundreds of arenas: its
memory climbed by about a gigabyte a minute until the pod was OOM-killed. Reproduced locally, a
full garbage collection found nothing to free, which is how this is told apart from a reference
cycle (the office plugin's case, `ooxml.lets_go`). Measured locally with sixteen slices of 24
threads rendering pages: 14 GiB after five rounds and still rising with the default, 0.8 GiB
and flat with two arenas, about 6% slower. The variable is read when the process starts, so it
is in the image and not in code; a release can override it in a plugin's `env`. Guard
`test_every_python_image_caps_its_arenas.py`.

Reports of up to 2 GB are read from disk, not memory. The PDF plugin fetches a file to disk
(`Step.fetch_path`, `MPA_PLUGIN_SPOOL_DIR`, `MPA_PLUGIN_SPOOL_MB`) and opens it there, writes the
searchable copy beside it and streams it to the core, which spools the upload to disk before it
goes to the store. A page walk opens the file again as it goes, since PDFium keeps every loaded
page's pictures until the document closes (1.9 GB for a walk over a 2 GB scan, 126 MiB since).
What remains in memory is the searchable copy while pypdf puts it together, about the original's
size, bounded per pod by `MPA_PDF_OVERLAY_MB` (4096). Plan the disk for it: in the chart `/tmp` is a disk-backed `emptyDir` without
a size limit, and a pod's spool keeps up to 8 GiB that no step holds plus what its slices hold;
a node short of ephemeral storage evicts the pod. In Compose `/tmp` is memory, so the backend
(`TMPDIR`) and the PDF plugin (`MPA_PLUGIN_SPOOL_DIR`) write to volumes at `/scratch`. A process killed for its memory leaves its spool behind; the next one removes it.

## Directory agents

Directory agents ([Directory agent](./dir-agent)) **dial in**; the core never connects to them.
The gateway has a second port only for them (`syncAgents.port`, service
`<release>-mpa-corpus-agents`), which serves nothing but `/api/connect/`; the UI port refuses
`/api/connect/`. That lets `syncAgents.from` admit exactly the agents' hosts (or the proxy before
them) without opening the UI to them, and the other way round. Use
`externalTrafficPolicy: Local` on the service so the policy sees real source addresses.

`syncAgents.agents` lists the plugin ids the agents are instances of (`dir` for the bundled
agent). Each gets a generated secret under `agent-<id>` that is registered in
`MPA_PLUGIN_SECRETS`; the agent reads it as `MPA_PLUGIN_SECRET`. The agent processes themselves
are not part of the release — they run where the files are.

## Checking without a cluster

```bash
helm lint deploy/helm/mpa-corpus
helm template mpa deploy/helm/mpa-corpus | kubeconform -strict -summary
uv run pytest python/app/tests/test_the_release_is_shielded.py
```

## Docker Compose (one machine)

`deploy/compose/compose.yaml` runs the same images on one machine without Kubernetes: Postgres
(`deploy/Dockerfile.postgres`, the image the chart runs), backend, the PDF, image, office and plain text plugins, the LibreOffice
helper and the gateway. Files are kept on a volume (`MPA_BLOB_BACKEND=local`) instead of an object
store. There is no orchestrator and no Ollama: each model runs in an engine of its own (see
[Without an orchestrator](#without-an-orchestrator)), outside the compose project, at the address
`.env` names. One chat model does everything that talks or looks (the agent and its helpers,
describing pictures, extraction), beside one embedding model; a reranker and PaddleOCR-VL are
optional.

```bash
cd deploy/compose
cp .env.example .env            # secrets (openssl rand -hex 32), models, addresses
docker compose build            # on the target architecture (arm64 for an arm64 machine)
docker compose up -d
```

Instead of building, a release's images can be pulled (`MPA_REGISTRY=ghcr.io/<owner>/<repo>/`,
`MPA_TAG=v1.2.3` in `.env`, then `docker compose pull`); they are published for amd64 and arm64.
Without a network on the target machine, build or pull where there is one and carry the images over:
`docker save $(docker compose config --images) | gzip > mpa-images.tar.gz`, then
`docker load < mpa-images.tar.gz` and `docker compose up -d --no-build`. The postgres image comes
along the same way. At runtime nothing is fetched from outside: no model, tokenizer, font or
script.

**The pipeline after the first start.** A fresh instance seeds its Standard pipeline with the
default model names and adopts its first run. Rebuild it onto the models the machine serves, once,
as soon as the backend is up and before the first files come in:

```bash
docker compose exec backend sh -c 'python tools/rebuild_standard_pipeline.py --save --revise \
  --embed "$MPA_EMBED_MODEL" --describe-model "$MPA_OLLAMA_CHAT_MODEL" \
  --meta-model "$MPA_OLLAMA_CHAT_MODEL" --deep-model "$MPA_OLLAMA_CHAT_MODEL" \
  --reranker "$MPA_RERANKER_MODEL" --ocr-model ""'
```

`--ocr-model ""` leaves the scans to Tesseract. With PaddleOCR-VL served, name it there, and add
`--ocr-engine tesseract_regions` unless a PaddleOCR-VL layout parser service runs
(`MPA_PADDLE_PARSER_URL`); `tesseract_regions` takes the regions from Tesseract and needs nothing
but the model. A step that still names a model nothing serves is red on its card.

**Widths.** The chart's step widths follow engines with 48 to 128 concurrent sequences. The compose
file starts from a fraction of that (`MPA_STEP_PARALLELISM`, `MPA_SCHEDULER_WORKERS`); raise them
once the engines are measured, in a `compose.override.yaml` beside the file.

**Shielding.** `core` and `convert` are internal networks: postgres and the plugins have no route
off the machine, the LibreOffice helper reaches only the office plugin, only the gateway publishes
a port, and only the backend is on `models`, the network that leads to the engines. Containers run
with a read-only root, no capabilities and `no-new-privileges`. Put a TLS proxy in front and set
`MPA_AUTH_COOKIE_SECURE=1`; dictation needs HTTPS in the browser.

**Shared memory.** Postgres gets `shm_size` 1 GB (`MPA_PG_SHM_SIZE`), for the same reason as in
the chart (see below).

## Switching from ParadeDB

Until 2026-12-16 the database was ParadeDB's image (Postgres 18 with `pg_search`, AGPL-3.0); now it
is `deploy/Dockerfile.postgres`, the official Postgres 18 image with Tiger Data's `pg_textsearch`
(PostgreSQL licence) built in. Both are Postgres 18 on Debian trixie with the same data directory,
user and collations, so the volume stays and nothing is dumped or restored. What has to go are the
extensions the new image cannot load: an index whose access method cannot be loaded makes its
table unreadable, and `item_text` carries ParadeDB's BM25 index.

1. **Before the switch, on the ParadeDB pod**, as the database user (`postgres.user`, a
   superuser):

   ```bash
   kubectl -n mpa-corpus exec deploy/<release>-mpa-corpus-postgres -- psql -U mpa -d mpa -c '\dx'
   for db in mpa template1; do
     kubectl -n mpa-corpus exec deploy/<release>-mpa-corpus-postgres -- psql -U mpa -d "$db" \
       -c 'DROP EXTENSION IF EXISTS pg_search, postgis_tiger_geocoder, postgis_topology, postgis, pg_ivm, vector CASCADE'
   done
   kubectl -n mpa-corpus exec deploy/<release>-mpa-corpus-postgres -- psql -U mpa -d postgres \
     -c 'DROP EXTENSION IF EXISTS pg_cron' -c 'DROP DATABASE IF EXISTS paradedb'
   ```

   ParadeDB's start script put all of these into every database; the tool uses none of them
   (its vectors are stored as bytes). `CASCADE` takes their own schemas (`tiger`, `topology`)
   along. `fuzzystrmatch` and `pg_stat_statements` are contrib and may stay.
2. **Build and roll out.** A release builds `mpa-postgres` with the other images; roll it out
   together with the backend's (the published chart pins both). The pod is
   recreated on the same volume and started with
   `shared_preload_libraries=pg_textsearch,pg_stat_statements` on the command line, which wins
   over the `pg_search,pg_cron,pg_stat_statements` ParadeDB wrote into the data directory's
   `postgresql.conf`. `pg_stat_statements` is preloaded so that "which statement costs what" has
   an answer (`SELECT … FROM pg_stat_statements`, once `CREATE EXTENSION pg_stat_statements` has
   run in the database; the tool itself neither needs nor creates it).
3. **First start of the backend.** It creates `pg_textsearch`, `pg_trgm` and `unaccent`, the
   configuration `mpa_search`, the BM25 index and the vocabulary `item_terms` from `item_text`
   (about 3 s per ten thousand pages; the log says "Building the BM25 index" and "Search
   vocabulary filled with … words"; 1.25 million rows took about eleven minutes, the
   backend's `startupProbe` allows an hour). Where step 1 was skipped, it drops `pg_search` itself —
   with its library gone, by pointing the old access method at a handler Postgres has built in,
   which needs the superuser the image's user is — and names any other extension it cannot load
   in a warning.
4. **Check.** `\dx` lists `pg_textsearch`, `pg_trgm`, `unaccent` and `plpgsql` (and what step 1
   left); the backend log has no "full-text search inactive"; a search in the UI finds and marks.

Back to ParadeDB, should it be needed: `DROP EXTENSION pg_textsearch CASCADE` on the new image
first, for the same reason the other way round, then the previous chart and backend.

With Docker Compose the same steps run through `docker compose exec postgres psql -U mpa -d …`,
and `docker compose build postgres` builds the image.

## Operations notes

- **One scheduler.** Keep `backend.replicas: 1`. A second process scheduling would hand the same
  work to a second model.
- **Plugin capacity.** `plugins.<id>.replicas` (default 1) runs several pods behind a plugin's
  Service; a plugin keeps nothing between requests, so replicas multiply its capacity. Widen
  `MPA_SCHEDULER_CPU_SLOTS` (slices per plugin at a time) to match, or the extra pods idle. A
  slice is one request to one pod, so a step reaches more than one pod only with
  `MPA_SCHEDULER_STEP_SLICES` above 1 (slices of one plugin step at once, each on files of its
  own). How much one PDF plugin pod does at once is set inside the pod (its OCR seats,
  `MPA_PDF_OCR_SEATS`, and its render seats, `MPA_PDF_RENDER_SEATS`). Replicas do not bound the
  memory of a pod: the Service routes each slice to a pod at random, so with eight slices over
  eight pods one pod routinely holds three or four. The render seats do: a rendered page is about
  0.3 GiB and a pod holds at most that many. The office plugin's equivalent is its parse budget
  (`MPA_OFFICE_PARSE_MB`, default 512): a parse holds about 3.5 times its file as objects, and a
  pod parses at most that many bytes of source at once. Helpers take the same key (`helpers.<name>.replicas`).
- **Postgres connections.** Every running slice holds a connection of its own. The chart starts
  Postgres with `max_connections` from `postgres.maxConnections` (default 200; empty = Postgres'
  own 100); raise it with `MPA_SCHEDULER_WORKERS`.
- **Postgres shared memory.** A parallel query gives each worker a shared memory segment of up to
  16 MB in `/dev/shm`; the runtime default of 64 MB fails under load ("could not resize shared
  memory segment"). The chart mounts a memory-backed `emptyDir` of `postgres.shmSize` (default
  1Gi; empty = none). What is in it counts against the container's memory limit.
- **Schema.** Laid at every start; there is no migration step to run.
- **Health.** `/api/health` is open without a session and is what probes and scripts ask. The PDF
  plugin has no liveness probe on purpose: an OCR call holds the interpreter and a liveness probe
  would kill the pod mid-slice.
- **What the tool reads** (which database, which bucket) is decided only by the release's
  environment; the UI neither shows nor changes it.
