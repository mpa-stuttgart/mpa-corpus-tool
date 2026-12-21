#!/usr/bin/env bash
#
# A development instance on this machine, without Docker.
#
# One tmux window, everything visible at once:
#
#   +-----------------+-----------------+-----------------+------------------+
#   | pdf-plugin      | image-plugin    | office-plugin   | plaintext-plugin |
#   |  its own server |  its own server |  its own server |  its own server  |
#   +-----------------+-----------------+-----------------+------------------+
#   | backend         | web             | pdf-ui          | image-ui         |
#   |  uv run dev     |  vite dev server|  rebuilt on save|  rebuilt on save |
#   +-----------------+-----------------+-----------------+------------------+
#   | office-ui       | plaintext-ui    | dir-agent       |                  |
#   |  rebuilt on save|  rebuilt on save|  dials the host |                  |
#   +-----------------+-----------------+-----------------+------------------+
#
# plus `office-convert`, the office plugin's helper (LibreOffice for .doc),
# when this machine has a LibreOffice: `soffice` on PATH, or
# MPA_CONVERT_SOFFICE naming one (and MPA_CONVERT_LD_LIBRARY_PATH for the
# libraries a userland install keeps elsewhere). Without it a .doc is an error
# item that says so, and everything else runs as before.
#
# In that order, because that is the order they must come up in: the host reads
# a plugin's manifest ONCE, at startup.
#
# The bottom row is why this is a script and not a line in a README.
#
# A plugin is a SERVICE — both first-party ones included. Each gets a process
# of its own, an address in MPA_PLUGINS, a shared secret, and it fetches the
# bytes of a report back through the host like any third party's would. There
# is no shorter path for being first-party, because a path only we can take is
# a path whose faults only third parties meet.
#
# And a plugin's browser module is a build product (js/pdf-plugin-ui,
# js/image-plugin-ui, js/office-plugin-ui and js/plaintext-plugin-ui -> the
# python packages that serve them), not in the
# repository, and whether a plugin has a surface at all is decided when the
# PLUGIN PROCESS imports it. So the order is fixed — write the configuration,
# seed a corpus, build once, then start the plugins, then the host, then
# watch.
#
#   scripts/dev.sh          start (or attach, if it is already running)
#   scripts/dev-stop.sh     stop
#
# First start adds what it needs to .env (gitignored; existing keys are never
# touched) and fabricates an invented corpus to look at — the real holdings are
# confidential and are not on this machine. Sign in with admin / admin.
#
# Ports and names via the environment:
#   MPA_PORT          API port           (default 8040)
#   MPA_WEB_PORT      dev server port    (default 5173)
#   MPA_WEB_HOST      dev server bind    (default vite's own: localhost only)
#   MPA_PDF_PLUGIN_PORT     the pdf plugin     (default 8091, first start
#   MPA_IMAGE_PLUGIN_PORT   the image plugin   (default 8092)  only —
#   MPA_OFFICE_PLUGIN_PORT  the office plugin  (default 8093)  afterwards
#   MPA_OFFICE_CONVERT_PORT its converter      (default 8094)
#   MPA_PLAINTEXT_PLUGIN_PORT the plain text plugin (default 8095)
#                      the addresses in .env are what count)
#   MPA_DEV_SESSION   tmux session name  (default mpa-dev)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SESSION="${MPA_DEV_SESSION:-mpa-dev}"

cd "$ROOT"

die() { printf 'dev: %s\n' "$*" >&2; exit 1; }
note() { printf 'dev: %s\n' "$*"; }

# `cargo` is here because the directory agent is a Rust program: it runs on a
# stranger's workstation, and a machine that holds files is not one that has a
# Python installed for our convenience.
for tool in tmux uv npm node cargo; do
    command -v "$tool" >/dev/null 2>&1 || die "$tool is not on PATH"
done

# A value from the shell, or from the .env the backend will read anyway, or the
# default. Without the middle one this script would print 8040 while the server
# listens wherever the .env says.
from_env() {
    local key="$1" fallback="$2" line
    line="$(printenv "$key" || true)"
    if [ -z "$line" ] && [ -f "$ROOT/.env" ]; then
        line="$(sed -n "s/^${key}=//p" "$ROOT/.env" | tail -1 | tr -d '"'"'" )"
    fi
    printf '%s' "${line:-$fallback}"
}

API_PORT="$(from_env MPA_PORT 8040)"
WEB_PORT="${MPA_WEB_PORT:-5173}"
# Only for the FIRST start, which is when the address is written into .env.
# After that the inventory in .env is the single source of truth and this
# variable is ignored — see the parse below.
PDF_PORT_DEFAULT="${MPA_PDF_PLUGIN_PORT:-8091}"
IMAGE_PORT_DEFAULT="${MPA_IMAGE_PLUGIN_PORT:-8092}"
OFFICE_PORT_DEFAULT="${MPA_OFFICE_PLUGIN_PORT:-8093}"
PLAINTEXT_PORT_DEFAULT="${MPA_PLAINTEXT_PLUGIN_PORT:-8095}"

# Already up? Then this is an attach, not a second instance. Two of these would
# fight over both ports and, worse, over the SQLite index.
#
# `=` before the name is not decoration: a tmux target matches by PREFIX, so
# `-t mpa-dev` finds `mpa-dev-test` and would happily kill it.
if tmux has-session -t "=$SESSION" 2>/dev/null; then
    note "session '$SESSION' is already running — attaching"
    # Attaching is not starting: nothing below this runs. The surfaces are the
    # ones that session built, and what each plugin CONTRIBUTES the host read
    # once, when it started. After a change to either — a node kind, a version,
    # `ui_sdk` — that session is answering out of the state it was started in,
    # and the interface shows the consequence rather than the cause.
    note "(not restarted — dev-stop.sh first if a manifest or a surface changed)"
    if [ -n "${TMUX:-}" ]; then exec tmux switch-client -t "=$SESSION"; fi
    exec tmux attach-session -t "=$SESSION"
fi

# A port that answers is somebody else's server: a leftover uvicorn, a second
# checkout, the deployment tunnelled here. Refusing is the only honest move —
# vite would silently pick 5174 and proxy /api to a backend that is not ours.
busy() {
    (exec 3<>"/dev/tcp/127.0.0.1/$1") >/dev/null 2>&1 && return 0
    # vite's default binding is `localhost`, which here is ::1 and nothing else.
    # A probe of 127.0.0.1 alone would call an occupied port free.
    (exec 3<>"/dev/tcp/::1/$1") >/dev/null 2>&1
}
busy "$API_PORT" && die "port $API_PORT is taken (MPA_PORT= to move the API)"
busy "$WEB_PORT" && die "port $WEB_PORT is taken (MPA_WEB_PORT= to move the web server)"

# --- the configuration -------------------------------------------------------
#
# Added key by key, never rewritten. An existing .env is somebody's working
# state — an ollama override, a gateway key, a machine pointed at a Postgres —
# and a script that overwrites one is a script nobody runs twice. A key that is
# already in there keeps its value, whatever it is.
ENV_ADDED=0
want() {   # key, value, comment (optional)
    local key="$1" value="$2" comment="${3:-}"
    [ -f .env ] && grep -q "^${key}=" .env && return 0
    if [ "$ENV_ADDED" = 0 ]; then
        printf '\n# --- development instance (added by scripts/dev.sh) ---------------------\n' >> .env
        ENV_ADDED=1
    fi
    [ -n "$comment" ] && printf '%b\n' "$comment" >> .env
    printf '%s=%s\n' "$key" "$value" >> .env
}

want MPA_DB_BACKEND sqlite
want MPA_BLOB_BACKEND local
want MPA_BLOB_DIR "$ROOT/data/dev-berichte" \
    "# The invented corpus, NOT Berichte-PDF/ — that name means the confidential\n# holdings on a machine that has them, and dummy PDFs have no business there."
want MPA_ANALYSIS_WORKER 0 \
    "# Off, because the analysis wants models: OCR, a VLM and an LLM per\n# document. Turn it on to watch the pipeline actually run — and remember that\n# exactly one process may schedule."
want MPA_RECONCILE 0
want MPA_PLUGINS "\"pdf=http://127.0.0.1:$PDF_PORT_DEFAULT,image=http://127.0.0.1:$IMAGE_PORT_DEFAULT,office=http://127.0.0.1:$OFFICE_PORT_DEFAULT,plaintext=http://127.0.0.1:$PLAINTEXT_PORT_DEFAULT\"" \
    "# The four first-party plugins, each as its own service on this machine —\n# the same kind of entry a third party's gets, because it is the same\n# contract. Without an entry no plugin is mounted and the watched surface is\n# built for nothing.\n#\n# \`image\` turns a .png/.jpg/.tif in the tree into a picture the platform's\n# own vision steps can describe. The fabricated corpus has several, so the\n# effect is visible without putting anything there by hand. \`office\` divides\n# .docx, .pptx and .xlsx (tools/office_demo.py puts some in a project), \`plaintext\` divides .txt\n# and .md into sections by line."
want MPA_PLUGIN_SECRETS '"pdf=dev,image=dev,office=dev,plaintext=dev,dir=dev"' \
    "# What the host presents to each plugin and the plugin checks — and what\n# a DIALLING plugin presents to the host, which is the directory agent's\n# half of the same arrangement. One entry per plugin id: sharing a secret\n# between two of them is how a secret stops meaning anything. A real\n# deployment takes these from its secret store; here they are a word,\n# because everything is on one machine."
want MPA_AUTH_ADMIN_USER admin \
    "# admin / admin. The third variable is what makes a password this short\n# acceptable, for this one bootstrapped account, on this kind of instance."
want MPA_AUTH_ADMIN_PASSWORD admin
want MPA_AUTH_ALLOW_WEAK_ADMIN 1
want MPA_IMPORT_TOKEN dev

[ "$ENV_ADDED" = 1 ] && note "added the missing development settings to .env"

# --- where the plugins listen -----------------------------------------------
#
# Read back out of the inventory the BACKEND will read, rather than kept as
# second variables beside it. The host looks for each plugin at exactly one
# address, and a script that started a process somewhere else would produce the
# most confusing of all outcomes here: everything up, no plugin, no error.
#
# An address that is not a loopback one is somebody pointing this instance at a
# plugin elsewhere. That is a legitimate thing to do, so the pane is left out
# instead of the address being overruled.
entry_for() {          # entry_for <variable> <plugin id>
    from_env "$1" "" | tr ',' '\n' | sed -n "s/^ *$2=//p" | tail -1
}

# port_for <plugin id> -> the loopback port, or empty with a note saying why.
#
# The notes go to STDERR, because this function's stdout IS its return value.
# On stdout the explanation becomes the port: the caller finds it non-empty,
# starts uvicorn on a port called "dev: MPA_PLUGINS names no image plugin",
# and then waits thirty seconds for it to answer.
port_for() {
    local id="$1" address
    address="$(entry_for MPA_PLUGINS "$id")"
    case "$address" in
        http://127.0.0.1:*|http://localhost:*) printf '%s' "${address##*:}" ;;
        "") note "MPA_PLUGINS names no $id plugin — no $id pane" >&2 ;;
        *)  note "$id plugin at $address (elsewhere) — no $id pane" >&2 ;;
    esac
}

# A .env written before a plugin existed carries the variable but not the
# entry, and `want` leaves an existing key alone — rightly, it is somebody's
# working state. So the inventory is topped up per PLUGIN ID rather than per
# variable. Without this every instance that predates a plugin silently never
# mounts it, and the only symptom is a node kind missing from the editor.
#
# Only ever ADDS an id that is absent: an address somebody has pointed
# elsewhere is an answer, and stays.
add_entry() {          # add_entry <variable> <id> <value>
    local key="$1" id="$2" value="$3" current tmp
    [ -n "$(entry_for "$key" "$id")" ] && return 0
    if [ -n "$(printenv "$key" || true)" ]; then
        note "$key is set in this shell and names no $id — add $id=$value there"
        return 0
    fi
    { [ -f .env ] && grep -q "^${key}=" .env; } || return 0
    current="$(sed -n "s/^${key}=//p" .env | tail -1)"
    current="${current//\"/}"; current="${current//\'/}"
    tmp="$(mktemp)"
    awk -v k="$key" -v v="${current:+$current,}$id=$value" \
        'index($0, k "=") == 1 { print k "=\"" v "\""; next } { print }' \
        .env > "$tmp" && cat "$tmp" > .env
    rm -f "$tmp"
    note "added $id to $key in .env"
}

add_entry MPA_PLUGINS image "http://127.0.0.1:$IMAGE_PORT_DEFAULT"
add_entry MPA_PLUGINS office "http://127.0.0.1:$OFFICE_PORT_DEFAULT"
add_entry MPA_PLUGINS plaintext "http://127.0.0.1:$PLAINTEXT_PORT_DEFAULT"
add_entry MPA_PLUGIN_SECRETS image dev
add_entry MPA_PLUGIN_SECRETS office dev
add_entry MPA_PLUGIN_SECRETS plaintext dev
add_entry MPA_PLUGIN_SECRETS dir dev

PDF_PORT="$(port_for pdf)"
PDF_SECRET="$(entry_for MPA_PLUGIN_SECRETS pdf)"
IMAGE_PORT="$(port_for image)"
IMAGE_SECRET="$(entry_for MPA_PLUGIN_SECRETS image)"
OFFICE_PORT="$(port_for office)"
OFFICE_SECRET="$(entry_for MPA_PLUGIN_SECRETS office)"
PLAINTEXT_PORT="$(port_for plaintext)"
PLAINTEXT_SECRET="$(entry_for MPA_PLUGIN_SECRETS plaintext)"
# The agent's half. Its own entry, because `dir` is a different plugin id and
# sharing one secret between two of them is how a secret stops meaning
# anything.
DIR_SECRET="$(entry_for MPA_PLUGIN_SECRETS dir)"
[ -n "$PDF_PORT" ] && busy "$PDF_PORT" \
    && die "port $PDF_PORT is taken, and MPA_PLUGINS points the pdf plugin at it"
[ -n "$IMAGE_PORT" ] && busy "$IMAGE_PORT" \
    && die "port $IMAGE_PORT is taken, and MPA_PLUGINS points the image plugin at it"
[ -n "$OFFICE_PORT" ] && busy "$OFFICE_PORT" \
    && die "port $OFFICE_PORT is taken, and MPA_PLUGINS points the office plugin at it"
[ -n "$PLAINTEXT_PORT" ] && busy "$PLAINTEXT_PORT" \
    && die "port $PLAINTEXT_PORT is taken, and MPA_PLUGINS points the plain text plugin at it"

# --- the npm workspace and the plugin surfaces ------------------------------
#
# Not just "is there a node_modules": a workspace that was added since the last
# install has no link in it, and the build below would fail with npm's
# "no workspaces found", which says nothing about the cause.
if [ ! -d js/node_modules ] || [ ! -e js/node_modules/@mpa/pdf-plugin-ui ] \
        || [ ! -e js/node_modules/@mpa/image-plugin-ui ] \
        || [ ! -e js/node_modules/@mpa/office-plugin-ui ] \
        || [ ! -e js/node_modules/@mpa/plaintext-plugin-ui ]; then
    note "installing the npm workspace"
    (cd js && npm install --no-audit --no-fund)
fi

# ONCE, before the plugin processes import themselves. `plugin.ui(...)` is
# decided at import time, so a plugin started before its first build is a
# plugin whose viewer is missing for the whole session — legal under the
# contract, invisible in the interface, and a confusing hour for whoever hits
# it.
#
# Since 2026-08-23 that hour is worse for the PDF plugin, because its surface
# is THE reader: without this build the host lists the plugin, runs its steps,
# and offers nothing to open a report with. The host has no reader of its own
# any more (`plugins.BUILTIN_VIEWS` is empty), which is the point — and the
# reason this line is not optional.
note "building the plugin surfaces once"
(cd js && npm run build --workspace @mpa/pdf-plugin-ui | tail -2)
(cd js && npm run build --workspace @mpa/image-plugin-ui | tail -2)
(cd js && npm run build --workspace @mpa/office-plugin-ui | tail -2)
(cd js && npm run build --workspace @mpa/plaintext-plugin-ui | tail -2)

# --- the session ------------------------------------------------------------
#
# Panes rather than windows, so all four are on screen: the interesting moment
# in this stack is usually two of them at once (a request in the backend and
# the plugin call it made, or a rebuild and the reload after it). The command
# is echoed first and the pane survives its exit, so a stack trace stays where
# it happened.
keep() {   # a shell line that runs a command and leaves the pane readable
    printf "printf '$ %%s\\n\\n' %s; %s; printf '\\n[%s ended (%%s)] enter for a shell\\n' \"\$?\"; read -r; exec \${SHELL:-bash}" \
        "$(printf '%q' "$2")" "$2" "$1"
}

# Big enough for twelve panes. Not a preference: below it tmux refuses to split
# and the missing process is the symptom nobody connects to a window size.
WINDOW_COLS=270
WINDOW_ROWS=66

pane() {   # title, command
    if [ -z "${STARTED:-}" ]; then
        tmux new-session -d -x "$WINDOW_COLS" -y "$WINDOW_ROWS" \
            -s "$SESSION" -n dev -c "$ROOT" "$(keep "$1" "$2")"
        STARTED=1
        # The size above is what new-session was ASKED for, not what the window
        # keeps: `window-size latest` hands the window to whichever client
        # attaches, and this script is usually started from a terminal panel a
        # few rows tall. A five-row window has no room for the fifth split, and
        # the layout block below is where that bites. Held at a workable size
        # until every pane exists; the last line of this block gives it back.
        tmux set-window-option -t "=$SESSION:dev" window-size manual >/dev/null
        tmux resize-window -t "=$SESSION:dev" \
            -x "$WINDOW_COLS" -y "$WINDOW_ROWS" >/dev/null
    else
        # Retiled after every split, not once at the end: split-window halves
        # the CURRENT pane, so without retiling the sixth split has two rows to
        # divide and fails.
        #
        # And a failed split STOPS this. It used to be swallowed — the tmux
        # error went to the terminal, `select-pane` succeeded after it, and the
        # script carried on and printed that the instance was up. One ran for a
        # day that way with no surface watchers and no directory agent: the
        # browser module on disk stayed the one from before an `ui_sdk` bump,
        # the host refused the whole plugin over it, and the interface lost a
        # node kind. An instance missing a third of its processes is worse than
        # one that did not start, because only the second kind says so.
        tmux split-window -t "=$SESSION:dev" -c "$ROOT" "$(keep "$1" "$2")" || {
            local size
            size="$(tmux display-message -p -t "=$SESSION:dev" \
                '#{window_width}x#{window_height}')"
            tmux kill-session -t "=$SESSION" 2>/dev/null || true
            die "tmux would not open the '$1' pane in a $size window"
        }
        tmux select-layout -t "=$SESSION:dev" tiled >/dev/null
    fi
    tmux select-pane -t "=$SESSION:dev" -T "$1"
}

# The plugins, first — and waited for below, because the host reads a manifest
# ONCE at startup. A backend that starts a second before a plugin answers is a
# backend that runs the whole session without it: the plugin is recorded
# unreachable, its node kinds are absent, and nothing fails anywhere.
#
# --reload watches each plugin's python (uvicorn's default pattern is *.py, so
# the surfaces the panes below rebuild do not restart them). What that reload
# does NOT do is re-tell the host what a plugin contributes — a changed
# manifest (a node kind, a version, a content type) needs the backend pane
# restarted as well.
# Everything about a plugin is DERIVED from its id: the package at
# python/<id>-plugin, the module mpa_<id>_plugin.service, the surface at
# @mpa/<id>-plugin-ui, the panes <id>-plugin and <id>-ui, and its entry in
# MPA_PLUGINS. Spelled out per plugin, these drift — which is how a pane named
# `plugin-ui` came to sit next to one named `image-ui`, building the PDF
# surface. A third plugin that keeps the convention is one word here; one that
# breaks it fails at startup rather than starting something subtly wrong.
serve_plugin() {       # serve_plugin <plugin id> <port> <secret> [helper env]
    pane "$1-plugin" "MPA_HOST=http://127.0.0.1:$API_PORT \
        MPA_PLUGIN_SECRET=$3 ${4:-} \
        uv run uvicorn mpa_$1_plugin.service:app \
        --host 127.0.0.1 --port $2 \
        --reload --reload-dir python/$1-plugin/src --log-level info"
}

# The surface, rebuilt on save. Vite writes the artefact into the python
# package the plugin serves it from, and the plugin reads it off disk per
# request — so neither process restarts for a surface change, a browser reload
# is enough. Only for a plugin running HERE: a surface watched for a plugin
# mounted from somewhere else is built for nothing.
watch_ui() {           # watch_ui <plugin id>
    pane "$1-ui" "cd js && npm run build --workspace @mpa/$1-plugin-ui -- --watch"
}

await_plugin() {       # await_plugin <name> <port>
    note "waiting for the $1 plugin on $2"
    local deadline=$((SECONDS + 30))
    until busy "$2"; do
        if [ "$SECONDS" -ge "$deadline" ]; then
            note "the $1 plugin did not answer — the backend starts without it"
            note "(read its pane, then restart the backend pane once it is up)"
            break
        fi
        sleep 0.2
    done
}

# A plugin's helper is a process like the plugin (`mpa_plugin_sdk.helpers`),
# found by the plugin in MPA_HELPER_<NAME>. In the release it runs without any
# network; here it is a loopback port, which is the same address to the plugin.
CONVERT_PORT="${MPA_OFFICE_CONVERT_PORT:-8094}"
SOFFICE="${MPA_CONVERT_SOFFICE:-$(command -v soffice || true)}"
OFFICE_HELPERS=""
if [ -n "$OFFICE_PORT" ] && [ -n "$SOFFICE" ] && [ -x "$SOFFICE" ]; then
    busy "$CONVERT_PORT" \
        && die "port $CONVERT_PORT is taken, and the office converter wants it"
    pane office-convert "MPA_CONVERT_SOFFICE=$SOFFICE \
        LD_LIBRARY_PATH=${MPA_CONVERT_LD_LIBRARY_PATH:-} \
        uv run uvicorn mpa_office_convert:app \
        --host 127.0.0.1 --port $CONVERT_PORT --log-level info"
    OFFICE_HELPERS="MPA_HELPER_CONVERT=http://127.0.0.1:$CONVERT_PORT"
elif [ -n "$OFFICE_PORT" ]; then
    note "no LibreOffice (soffice, MPA_CONVERT_SOFFICE) — no office-convert pane, a .doc stays unread"
fi

[ -n "$PDF_PORT" ] && serve_plugin pdf "$PDF_PORT" "$PDF_SECRET"
[ -n "$IMAGE_PORT" ] && serve_plugin image "$IMAGE_PORT" "$IMAGE_SECRET"
[ -n "$OFFICE_PORT" ] && serve_plugin office "$OFFICE_PORT" "$OFFICE_SECRET" "$OFFICE_HELPERS"
[ -n "$PLAINTEXT_PORT" ] && serve_plugin plaintext "$PLAINTEXT_PORT" "$PLAINTEXT_SECRET"
[ -n "$PDF_PORT" ] && await_plugin pdf "$PDF_PORT"
[ -n "$IMAGE_PORT" ] && await_plugin image "$IMAGE_PORT"
[ -n "$OFFICE_PORT" ] && await_plugin office "$OFFICE_PORT"
[ -n "$PLAINTEXT_PORT" ] && await_plugin plaintext "$PLAINTEXT_PORT"

# --- something to look at ---------------------------------------------------
#
# The real holdings are confidential and are not on this machine, so the corpus
# is invented: real PDFs with real text layers, ingested through the real path,
# and a file tree below most of them — sources, measurements, pictures and
# annexes, each a real file of its type. `--if-empty` makes this a no-op on
# every start after the first.
#
# AFTER the plugins are answering, and that is not a preference. The first
# touch of the corpus seeds the default pipeline, and the seed draws one branch
# per part type some enabled plugin produces (`plugins.subdivided_types`). A
# process that has not loaded the plugins sees none of them, so it draws a bare
# file lane — a source and the attribute steps, no divider, no analysis — and
# `ensure_seeded` returns early ever after, so that stays the default pipeline
# of the instance for good. This ran twelve lines above the plugin start until
# 2026-08-25, which is exactly how this instance ended up with an active
# pipeline that had no picture branch while the image plugin was enabled
# throughout.
#
# `MPA_DEV_FABRICATE=0` (shell or .env) skips this and the demo share below:
# an instance filled with real, public documents (tools/public_demo.py) has no
# use for invented ones beside them, and an empty share would get them.
FABRICATE="$(from_env MPA_DEV_FABRICATE 1)"
if [ "$FABRICATE" != 0 ]; then
    note "seeding the corpus if it is empty"
    uv run python tools/fabricate_corpus.py --if-empty --projects 14 --pages 7 \
        | tail -3 || note "no corpus was fabricated (see above) — starting anyway"
fi

# The API. `uv run dev` forces local SQLite and file-based reports even when an
# ops env is still set in the shell, watches the application and the engine, and
# turns the plugin-UI cache off (a watched surface is rebuilt under an unchanged
# manifest digest, so a cached answer would be the bundle from before the edit).
pane backend "MPA_PORT=$API_PORT uv run dev"

# The web application. The proxy target is pinned to the API this script
# started, so moving the API with MPA_PORT does not quietly leave the page
# talking to 8040.
WEB_HOST_ARG=""
[ -n "${MPA_WEB_HOST:-}" ] && WEB_HOST_ARG="--host $MPA_WEB_HOST"
pane web "cd js && MPA_API_TARGET=http://127.0.0.1:$API_PORT \
    npm run dev --workspace app -- --port $WEB_PORT --strictPort $WEB_HOST_ARG"

[ -n "$PDF_PORT" ] && watch_ui pdf
[ -n "$IMAGE_PORT" ] && watch_ui image
[ -n "$OFFICE_PORT" ] && watch_ui office
[ -n "$PLAINTEXT_PORT" ] && watch_ui plaintext

# A directory agent, mirroring a folder of this machine. It is the OTHER kind
# of plugin: it does not listen anywhere, it dials the backend and keeps the
# socket, because the machine that holds files usually cannot be reached from
# the platform. Started after the backend for that reason — it retries anyway,
# but a pane whose first line is a connection is easier to read than one whose
# first three are refusals.
#
# What it mirrors is a scratch directory, filled — while it is empty — with the
# same invented files the corpus is made of (tools/fabricate_share.py). An
# empty share shows the connection working and nothing else; put a folder in
# there yourself and it is mirrored just the same. Make a project of kind
# "Verzeichnis" in the interface: the tree appears, the bytes stay here, and a
# change under it shows up without anybody pressing anything.
#
# What it mirrors and on what terms is a FILE (data/dev-agent.yaml, written
# below on first start and yours to edit afterwards), because a flag cannot say
# it: whether a directory is one project or a shelf of them, whether it appears
# in the corpus by itself or waits to be picked, and which of upload, delete and
# rename the platform may do there are four answers per directory and not one
# per agent.
#
# `tools/dir_agent_demo.py` lays out three directories and writes the
# configuration that names them, so this instance has one of each in front of
# it rather than one setting turned on:
#
#   data/dev-freigabe   a shelf of projects  · creates them itself · all three
#   data/dev-archiv     one project          · waits to be picked  · read-only
#   data/dev-eingang    one project          · creates itself      · uploads
#
# That is the point of doing it here: the write half of the protocol and the
# refusal half are both reachable in the interface, next to each other, from
# one agent. It leaves a directory that already has something in it alone, and
# it never rewrites an existing configuration.
if [ "$FABRICATE" != 0 ]; then
    uv run python tools/dir_agent_demo.py --host "ws://127.0.0.1:$API_PORT" \
        --instance werkstatt | tail -4 \
        || note "the demo share stayed as it was (see above) — starting anyway"
fi
[ -f "$ROOT/data/dev-agent.yaml" ] \
    || die "data/dev-agent.yaml is missing (MPA_DEV_FABRICATE=0 writes none)"
pane dir-agent "MPA_PLUGIN_SECRET=$DIR_SECRET     cargo run --release --quiet --manifest-path $ROOT/rust/dir-agent/Cargo.toml     -- --config $ROOT/data/dev-agent.yaml"

tmux select-layout -t "=$SESSION:dev" tiled >/dev/null
# Every pane exists — the window may follow a client again.
tmux set-window-option -t "=$SESSION:dev" window-size latest >/dev/null
tmux set-window-option -t "=$SESSION:dev" pane-border-status top >/dev/null
tmux set-window-option -t "=$SESSION:dev" pane-border-format " #{pane_title} " >/dev/null
tmux set-window-option -t "=$SESSION:dev" automatic-rename off >/dev/null
# A second window for ad-hoc work, so the first one stays what it is: the view.
tmux new-window -d -t "=$SESSION" -n shell -c "$ROOT"

# `:+` and `:-` on the same variable are not an if/else — a set variable
# satisfies BOTH, so the address printed as "http://127.0.0.1:80918091". Built
# here instead, where it is one branch.
where() { if [ -n "$1" ]; then printf 'http://127.0.0.1:%s' "$1"; \
          else printf 'elsewhere, or off (see MPA_PLUGINS)'; fi; }
PDF_WHERE="$(where "$PDF_PORT")"
IMAGE_WHERE="$(where "$IMAGE_PORT")"
OFFICE_WHERE="$(where "$OFFICE_PORT")"
PLAINTEXT_WHERE="$(where "$PLAINTEXT_PORT")"

cat <<EOF

dev: '$SESSION' is up.

  web        http://localhost:$WEB_PORT        sign in as admin / admin
  api        http://127.0.0.1:$API_PORT/api
  pdf plugin $PDF_WHERE
  img plugin $IMAGE_WHERE
  office     $OFFICE_WHERE
  plaintext  $PLAINTEXT_WHERE
  panes      pdf-plugin · image-plugin · office-plugin · plaintext-plugin
             backend · web · pdf-ui · image-ui · office-ui · plaintext-ui
             dir-agent
             ${OFFICE_HELPERS:+office-convert (LibreOffice for .doc)}
             (window 2: a plain shell)

  attach     tmux attach -t $SESSION
  stop       scripts/dev-stop.sh
  more data  uv run python tools/fabricate_corpus.py --reset --projects 40

The first-party plugins are services like any other plugin: their own
processes, their own addresses, and the report bytes fetched back through the
host. Their handlers reload when you save them; what a plugin CONTRIBUTES (node
kinds, version, content types) the host read at startup, so change one of those
and restart the backend pane too. The browser modules are watched and only need
a page reload.

The image plugin brings no analysis of its own. Wire \`vision.describe\` behind
its \`image:extract\` in the pipeline editor and the platform's own steps
describe a photograph exactly as they describe a crop out of a PDF — same
prompt, same model, same statement. That is the whole point of it.
EOF

if [ -t 1 ]; then
    if [ -n "${TMUX:-}" ]; then exec tmux switch-client -t "=$SESSION"; fi
    exec tmux attach-session -t "=$SESSION"
fi
