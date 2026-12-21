# Testing and code quality

Tests in this repository do two jobs. They check behaviour, as everywhere. And many of them
are **guards**: executable invariants that keep a design decision true after the people who
made it have moved on. A guard is named after the sentence it protects
(`test_nothing_leaves_the_house.py`, `test_a_node_is_keyed_by_its_own_version.py`), so a red
guard tells you which rule you are about to break, not only which line.

## Running the tests

| Suite | Command | Where |
|---|---|---|
| Python (all packages) | `uv run pytest` | repository root |
| Engine only | `uv run pytest python/corpus-pipeline` | repository root |
| Lint gate | `uv run ruff check` | repository root |
| JavaScript (all workspaces) | `npm test` | `js/` |
| Type check | `npm run typecheck` | `js/` |
| Plugin runtime import map | `npm run verify:plugin-runtime --workspace app` | `js/` |
| Directory agent | `cargo test` | `rust/dir-agent` |
| Directory agent end to end | `uv run python tools/e2e_dir_agent.py [--keep]` | repository root |

`uv run pytest` runs every Python suite listed in `testpaths` of the root `pyproject.toml`: the
app, the engine, the plugin SDK, the three plugins and the office converter. The suites run
without an index and without a network; whatever needs a real database belongs in a benchmark,
not here.

**On Postgres.** The `db` fixture is SQLite. With `MPA_TEST_DB_BACKEND=postgres` and
`MPA_TEST_PG_DSN` (a superuser's DSN on a server that preloads `pg_textsearch`) it makes a
throwaway database per test instead, and the search tests run against the real index:

```bash
MPA_TEST_DB_BACKEND=postgres MPA_TEST_PG_DSN=postgresql://postgres@127.0.0.1:5432/postgres \
  uv run --with "psycopg[binary]" pytest python/app/tests/test_the_postgres_search_runs_on_pg_textsearch.py \
  python/app/tests/test_search_items.py python/app/tests/test_search_order.py
```

A server for it: the image `deploy/Dockerfile.postgres`, or a Postgres 18 with pg_textsearch
built from its release (`make with_llvm=no install`) and
`shared_preload_libraries = 'pg_textsearch'`. Tests that only make sense on SQLite skip there.

The lint gate selects only the undefined-name family (`F821`, `F822`, `F823`). A rename that
reaches the import but not the call site binds no name, and Python only notices when that line
runs; tests do not cover every branch, so a lint does. The backend image runs the same gate at
build time.

The directory agent has two halves that cannot meet in the middle: `cargo test` knows the
protocol and has never seen a corpus; `uv run pytest` knows the corpus and answers its own
sockets. `tools/e2e_dir_agent.py` starts a backend on a scratch database, builds the agent,
points it at a fabricated share (`tools/dir_agent_demo.py`) and walks through what a person
would do with it. The exit code is the number of failed checks.

::: tip
If a live model check disagrees with the tests, the Vite dev server may be serving a stale
module. Restart the web pane before suspecting the diff.
:::

## Browser audits

The unit suites test each surface against fixtures; the browser audits in
`python/app/tests/e2e/` look at the running app in headless Chromium the way a person
would, at many widths, in light and dark. They are not collected by pytest (no file is
named `test_*.py`): they need servers, a browser and a minute or ten.

One-time setup:

```bash
uv sync --group e2e                    # Playwright is an optional dependency group
.venv/bin/playwright install chromium
(cd js && npm ci)                      # axe-core for the accessibility probe
```

`run_audit.py` starts its own backend on port 8140 and Vite on 5273, with the database,
blobs and agent checkpoints in a scratch directory and the workers off, so it runs beside
a dev instance on 8040/5173 without touching it. It signs in as the first account of the
fresh instance (the global admin), runs the probes and stops every server it started:

```bash
.venv/bin/python python/app/tests/e2e/run_audit.py --all     # every probe, one server pair
.venv/bin/python python/app/tests/e2e/run_audit.py --axe     # a single probe
```

| Flag | Probe | What it checks |
|---|---|---|
| `--smoke` | `smoke_ui.py` | The app shell mounts without severe console errors. |
| (default) | `ui_audit.py` | Overlap, clipping and horizontal overflow on every page and width. |
| `--axe` | `axe_audit.py` | axe-core rules, serious and critical violations fail. |
| `--composer` | `composer_audit.py` | The composer's controls wrap cleanly down to the narrowest box. |
| `--models` | `model_switch.py` | Model pickers in the composer, the settings and the pipeline inspector. |
| `--dialogs` | `dialog_audit.py` | The dialogs the page sweep skips: they fit, and their controls stay reachable. |
| `--keyboard` | `keyboard_audit.py` | Every control is reachable and visibly focused by keyboard. |
| `--mobile` | `mobile_audit.py` | Phone viewports: no sideways scroll, targets of at least 24 px. |
| `--states` | `states_audit.py` | Failing and sleeping services: the page stays usable and explains itself. |
| `--stress` | `stress_audit.py` | Long names, many entries and both languages do not break a layout. |
| `--zoom` | `zoom_audit.py` | Text enlarged to 200 % in the same window keeps every page usable (WCAG 1.4.4). |
| `--layout` | `layout_adapt_audit.py` | Columns opening, folding and closing hand their space on correctly. |
| `--swarm` | `swarm_column_probe.py` | The swarm column while a recorded swarm plays (through `swarm_stream_stub.py` and a second Vite on 5274). |

Every probe writes screenshots to the scratch directory and exits non-zero on a finding;
`--all` ends with a summary of all of them. Guided tours are switched off in every probe
(`audit_context.py`): a tour popover floats over the page by design and would read as an
overlap.

Two checks run in-process against a corpus made by the real ingest instead of a browser:
`api_surface.py` (projects, documents, search with umlauts, content and range reads, node
types, the runs page) and `reconciliation.py` (a file's bytes replaced on the share, then the
sweep, search, viewer and citations). Point `MPA_SQLITE_PATH` and `MPA_BLOB_DIR` at a scratch
directory, fabricate a corpus with `tools/fabricate_corpus.py --projects 8 --pages 5`, then
run the script with the same variables. `reconciliation.py` deletes derived data, which is
why neither runs against a developer's database by default. `live_check.py` points the same
DOM audit at a deployment (`MPA_LIVE`), read-only and signed out.

## Guards: invariants as tests

A selection of the most important guards. Each enforces one rule from these pages.

| Guard | Package | Invariant |
|---|---|---|
| `test_the_engine_reads_no_format.py` | engine | The engine opens no file format; dividing a file is the claiming plugin's job. |
| `test_step_contract.py` | engine | The fingerprint of every node kind is frozen; a changed prompt or default shows up as a diff. |
| `test_a_node_is_keyed_by_its_own_version.py` | engine | A plugin step is keyed by its node version, not by every manifest change. |
| `test_a_merge_takes_the_reading_its_edge_ranks_first.py` | engine | Among equally near readings, edge precedence decides. |
| `test_no_model_looks_at_a_picture_at_the_lowest_level.py` | engine | No vision model runs on the lowest analysis level. |
| `test_text_rag_*.py` | engine, app | Passages are items, chunking is deterministic, the text-RAG pipeline validates. |
| `test_nothing_leaves_the_house.py` | app | No external model, no web search, no route that sends bytes outside. |
| `test_everything_needs_a_sign_in.py` | app | Walks every route: without a session, only the named open doors answer. |
| `test_a_group_sees_only_its_projects.py` | app | Visibility is group membership or a share, nothing else. |
| `test_a_group_analyses_its_own_holdings.py` | app | A pipeline computes only its domain's projects; live rows belong to the file's own group. |
| `test_the_release_is_shielded.py` | app | Renders the Helm chart: deny-all network policy, non-root, read-only root (skipped without `helm`). |
| `test_the_embedder_takes_the_vllm_route.py` | app | A mapped embedding model uses the OpenAI-compatible route. |
| `test_the_wake_carries_the_control_token.py` | app | Waking a model service carries the control token; a ready service is not woken. |
| `test_no_prompt_names_a_department.py` | app | Default prompts describe no particular department or holdings. |
| `test_the_standard_pipeline_is_rebuilt.py` | app | The three-level standard pipeline can be rebuilt in place and keeps its invariants. |
| `test_a_claim_lights_its_sentence.py` | app | A citation click highlights the sentence the claim rests on. |
| `test_the_tool_is_called_mpa_corpus.py` | app | The product name is consistent in every versioned file. |
| `test_every_package_names_its_licence.py` | app | The root `LICENSE` is the Apache License 2.0, and every pyproject, package.json and Cargo.toml names `Apache-2.0`. |
| `test_no_dependency_is_copyleft.py` | app | No locked dependency is under a copyleft licence unless an entry in its allowlist says why (see [Licences](#licences)). |
| `test_contract_only.py`, `test_image_contract_only.py` | plugins | First-party plugins use only the public contract. |
| `test_only_ocr_seats_starts_tesseract.py` | pdf plugin | Only `ocr_seats` starts a process (the `tesseract` command line, one per call); a crash or a hang there costs the call, not the plugin. |
| `test_a_helper_runs_in_a_box.py` | plugin SDK | A helper runs isolated: empty environment, limits, its own process group. |
| `test_a_derived_form_is_made_once.py` | plugin SDK | A derived form (e.g. a converted document) is made once and reused. |
| `storageKeys.test.ts` | web app | Every browser storage key is declared in `lib/storageKeys.ts`. |
| `motion.test.ts` | web app | Motion is defined in one place (`motion.css`), in four roles. |
| `i18n.test.ts` | editor | Every catalogue key exists in both languages. |

When you change a rule on purpose, change its guard in the same commit, and update the
documentation that states the rule. When you add a rule, add a guard.

### The step contract in practice

`test_step_contract.py` will turn red when you edit a prompt, a parameter default or the hash
rule. That is intended. A silent re-key would leave every row in place while every query looks
under new keys — the corpus reads empty and no error appears anywhere. Read the diff, decide
whether the recompute is wanted, and commit the new constant with the change.

## Conventions

- **Unique test file names, repository-wide.** pytest collects several packages in one run;
  two `test_utils.py` would collide.
- **Name a test after the behaviour it protects**, as a sentence: `test_a_failure_can_be_opened.py`.
- **English code.** Identifiers, comments, docstrings, tests, commit messages, SQL, CLI output
  and logs are English.
- **German only as content.** Localisation catalogues (`backend/i18n/de.py`,
  `js/app/src/i18n/locales/de.ts`, the editor's `src/i18n/`, the plugin UIs' `messages.ts`),
  LLM prompts, corpus vocabulary
  and the German keywords of the query language. Use proper umlauts.
- **No literals in user-visible strings.** Every string goes through i18n, and every key exists
  in both languages, with the same placeholders. Tests hold each catalogue pair to that: the
  app's and the editor's (`locales.test.ts`, `i18n.test.ts`), each plugin UI's
  (`messages.catalogue.test.ts`) and the backend's,
  including the agent's `_STRINGS` and the plugin manifests
  (`test_every_message_is_said_in_both_languages.py`).
- **Markdown is English, the docs are bilingual.** READMEs, `CLAUDE.md` and every other
  Markdown file are English; the docs site has every page in both languages
  (`test_every_docs_page_has_its_counterpart.py`).
- **No emojis** in user-visible strings.
- **Browser storage keys** are declared in `js/app/src/lib/storageKeys.ts` (`mpa-*`).

## Code quality targets

| Target | Tool | Command |
|---|---|---|
| Functions of at most 50 code lines | [lizard](https://github.com/terryyin/lizard) | `lizard -T nloc=50 -w python js/app/src js/corpus-pipeline-editor/src` |
| No copy-paste duplication | lizard's duplicate extension | `lizard -Eduplicate python js/app/src` |
| No undefined names | ruff | `uv run ruff check` |

Long modules are acceptable when they hold one idea; long functions are not. When a function
grows past the limit, split it along the steps it already names in its comments — the
docstring usually says what those steps are.

## Dependency updates

New releases of third-party packages are taken only after a **two-day cooldown**. A
compromised release is usually discovered and yanked within hours; waiting two days keeps it
out of the lock files.

| Ecosystem | Setting |
|---|---|
| npm | `min-release-age=2` in `.npmrc` (days) |
| uv | `exclude-newer` in `[tool.uv]` of `pyproject.toml`, set to a date at least two days back |

Update one ecosystem at a time, run the full suites, and commit the lock file with the reason
for the update.

## Licences

The repository is to be released under a permissive licence, so nothing linked into its
programs may be under the GPL, the AGPL or the SSPL. `python/app/tests/test_no_dependency_is_copyleft.py`
reads the three lock files and the licence every locked package declares:

| Ecosystem | Packages | Licence read from | Dev-only is |
|---|---|---|---|
| Python | `uv.lock`, markers evaluated for Linux on x86_64 and aarch64 | the distribution's metadata (`License-Expression`, else the `License ::` classifiers, else the first line of `License`), from the environment or from the unpacked wheel in uv's cache | what only the root's dependency groups and the members' `dev-dependencies` reach; every member's `dependencies` and extras are shipped |
| npm | `js/package-lock.json`, `docs/package-lock.json` | the lock's `license` field | an entry with `"dev": true` |
| Rust | `rust/dir-agent/Cargo.lock` | the crate's `Cargo.toml` in `~/.cargo/registry/src` (crates of other platforms are not downloaded and not read; without a registry the check is skipped) | nothing: the agent has no dev-dependencies |

A permissive licence passes. A weak copyleft (LGPL, MPL, EPL) passes only with an entry in
the test's `ALLOWED` list, which says where the package is used: `shipped`, `build` (a build
tool npm marks as a production dependency, such as lightningcss) or `dev` (which fails if the
lock ever ships the package). A strong copyleft or an unreadable licence fails in anything
shipped. An SPDX `OR` is judged by its best alternative, an `AND` by its worst part. An entry
that matches no locked package fails too, so the list shrinks with the dependencies. A strong
copyleft on its way out may hold a `pending` entry; PyMuPDF (AGPL-3.0) had one until the PDF
and image plugins left it on 2026-12-16.

`python/app/tests/test_nothing_imports_pymupdf.py` keeps PyMuPDF out of the source as well:
it reads every versioned Python file (plugins, engine, app, tests, tools) for an import of
`fitz` or `pymupdf`, by statement or through `pytest.importorskip` and `importlib`. The lock
file guard alone would not see a test or a tool that imports it on a machine where it is
still installed. Fixtures are drawn with reportlab and pypdf, PDFs read through
`mpa_pdf_plugin.engine`.

The deploy extras (psycopg, boto3, mlflow-tracing) are not in the default development
environment; the test reads them from uv's cache and asks for `uv sync --all-extras` if it
does not hold them.

Separate programs in the images (PostgreSQL with pg_textsearch, Tesseract, LibreOffice, BusyBox) are not
linked and not checked; `THIRD_PARTY_NOTICES.md` at the repository root lists them with the
weak-copyleft dependencies and what each asks for. The repository itself is Apache-2.0
(`LICENSE`, `NOTICE`).
