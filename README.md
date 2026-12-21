# MPA-Corpus

A research assistant over the test and research reports of the MPA, a
materials testing institute. It indexes a document holding page by page, runs
a configurable analysis pipeline over it (text layer, OCR, vision models,
metadata extraction, embeddings), and answers questions through a research
agent whose every claim cites a report and a page. All models run on local
services; nothing leaves the house.

Documentation: [`docs/`](docs/index.md) (English) and [`docs/de/`](docs/de/index.md)
(German), built with VitePress (`cd docs && npm install && npm run dev`).

## Packages

One repository, one tool:

| Path | Package | What it is |
|---|---|---|
| `python/app` | `mpa-corpus-app` | The core: FastAPI backend, research agent, search, storage, auth |
| `python/corpus-pipeline` | `mpa-corpus-pipeline` (`mpa_corpus`) | The analysis engine: node catalogue, step fingerprints, derived open work, executors, runs, scheduler |
| `python/plugin-sdk` | `mpa-plugin-sdk` | What a third party writes a plugin with (example: `python/plugin-sdk/examples/wordcount/`) |
| `python/pdf-plugin`, `python/image-plugin`, `python/office-plugin`, `python/plaintext-plugin` | `mpa-*-plugin` | The file-type plugins, each a service of its own |
| `python/office-convert` | `mpa-office-convert` | A helper without network access: LibreOffice conversion of legacy Office formats |
| `js/app` | `@mpa/app` | The web interface (Vue 3, Vite, Tailwind) |
| `js/corpus-pipeline-editor` | `@mpa/corpus-pipeline-editor` | Pipeline editor and run view |
| `js/plugin-sdk` | `@mpa/plugin-sdk` | Types and helpers for a plugin's browser UI |
| `js/*-plugin-ui` | | The readers of the PDF, image, Office and plain text plugins |
| `rust/dir-agent` | `mpa-dir-agent` | Mirrors directories on another machine into the holdings; it calls the core |
| `deploy/helm/mpa-corpus`, `deploy/compose` | | The Helm chart (a cluster) and Docker Compose (one machine), from the same images |

## Development

Requirements: Python 3.13 with [uv](https://docs.astral.sh/uv/),
Node.js 24 with npm, and for the directory agent a Rust toolchain. Models are
reached through an Ollama-compatible endpoint or OpenAI-compatible (vLLM)
services; see `.env.example` for the switches.

```bash
uv sync                  # Python workspace
(cd js && npm install)   # JS workspaces
cp .env.example .env     # then point MPA_OLLAMA_BASE at your model endpoint
scripts/dev.sh           # PDF plugin, API, Vite dev server, plugin UI watch
                         # build and a directory agent in one tmux session
scripts/dev-stop.sh
```

The first start invents a small corpus (`tools/fabricate_corpus.py`, German
dummy reports with real text layers) into `data/dev-berichte/` and creates the
account `admin` / `admin`. The analysis worker stays off until
`MPA_ANALYSIS_WORKER=1`; exactly one process may schedule.

The API alone: `uv run dev` (watch mode on `127.0.0.1:8040`, local SQLite and
blob directory). The interface alone: `npm run dev --workspace @mpa/app` in `js/`,
which proxies `/api` to the same address.

Storage is chosen by environment: SQLite and a local directory by default,
Postgres with pg_textsearch (`MPA_DB_BACKEND=postgres`, `MPA_PG_DSN`) and an S3 store
(`MPA_BLOB_BACKEND=s3`) in a deployment
(`uv sync --extra postgres --extra s3`).

## Tests

```bash
uv run pytest            # Python, from the repository root
(cd js && npm test)      # JS workspaces
(cd rust/dir-agent && cargo test)
```

`python/corpus-pipeline/tests/test_step_contract.py` freezes the fingerprint of
every node kind: a changed prompt or default turns it red on purpose.

## Deployment

Through the Helm chart [`deploy/helm/mpa-corpus`](deploy/helm/mpa-corpus) on a
cluster (gateway, backend, Postgres, rustfs and the plugins in one release
behind deny-all network policies, see [`deploy/helm/README.md`](deploy/helm/README.md)),
or with Docker Compose on one machine ([`deploy/compose`](deploy/compose)).
Both run the same images; [`docs/develop/deployment.md`](docs/develop/deployment.md)
describes them.

## Releases

A release is a tag `v<major>.<minor>.<patch>` on `main` (a suffix such as
`-rc.1` marks a pre-release). The tag is the only place the version is
written: [`release.yml`](.github/workflows/release.yml) builds the eight
images for linux/amd64 and linux/arm64 and publishes them to the GitHub
container registry as `ghcr.io/<owner>/<repo>/mpa-<image>:v1.2.3`, then the
Helm chart beside them as `oci://ghcr.io/<owner>/<repo>/charts/mpa-corpus`,
version `1.2.3`, pinned to the digests it just pushed. The GitHub release of the
tag carries the directory agent (`rust/dir-agent`) for Linux, Windows and
macOS.
[`check.yml`](.github/workflows/check.yml) runs the tests on every push and
pull request. `scripts/release-images.sh build v0.0.0-try` is the same image
build on a local Docker daemon.

## License

Apache License 2.0, see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE)
(Copyright 2026 The MPA-Corpus contributors). The third-party components that
ask for more than a copyright notice are listed in
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
