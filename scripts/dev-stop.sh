#!/usr/bin/env bash
#
# Stop what scripts/dev.sh started.
#
# Killing the tmux session is enough for the four processes it owns — they are
# its children and die with it. What this adds is the check afterwards: a
# uvicorn reloader that outlived its window, or an instance somebody started by
# hand, still holds the port, and "the port is taken" the next morning is a
# worse puzzle than one line of output now.
#
#   scripts/dev-stop.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SESSION="${MPA_DEV_SESSION:-mpa-dev}"
API_PORT="${MPA_PORT:-8040}"
WEB_PORT="${MPA_WEB_PORT:-5173}"

# The plugin's port is not a variable of its own: it is wherever the inventory
# the backend reads points, exactly as in dev.sh. Same parse, same source.
from_env() {
    local key="$1" line
    line="$(printenv "$key" || true)"
    if [ -z "$line" ] && [ -f "$ROOT/.env" ]; then
        line="$(sed -n "s/^${key}=//p" "$ROOT/.env" | tail -1 | tr -d '"'"'" )"
    fi
    printf '%s' "$line"
}

# Every plugin the inventory names here, not just the first one that ever
# existed: dev.sh refuses to start while ANY plugin port answers, so a
# leftover image plugin this said nothing about was a port taken by nobody.
PLUGIN_PORTS=""
for id in pdf image office; do
    address="$(from_env MPA_PLUGINS | tr ',' '\n' | sed -n "s/^ *$id=//p" | tail -1)"
    case "$address" in
        http://127.0.0.1:*|http://localhost:*)
            PLUGIN_PORTS="$PLUGIN_PORTS ${address##*:}" ;;
    esac
done

note() { printf 'dev-stop: %s\n' "$*"; }

command -v tmux >/dev/null 2>&1 || { note "tmux is not on PATH"; exit 0; }

if tmux has-session -t "=$SESSION" 2>/dev/null; then
    tmux kill-session -t "=$SESSION"
    note "session '$SESSION' stopped"
else
    note "no session '$SESSION'"
fi

# tmux does not wait for the processes to go, so neither does the check.
sleep 1

# Both loopbacks, the same probe dev.sh uses to refuse a start: vite binds
# `localhost`, which here is ::1 and nothing else, so a v4-only probe calls the
# one port most likely to be left behind free — and then dev.sh dies on it.
busy() {
    (exec 3<>"/dev/tcp/127.0.0.1/$1") >/dev/null 2>&1 && return 0
    (exec 3<>"/dev/tcp/::1/$1") >/dev/null 2>&1
}
for port in "$API_PORT" "$WEB_PORT" $PLUGIN_PORTS; do
    if busy "$port"; then
        note "port $port still answers — something else is serving it"
        if command -v ss >/dev/null 2>&1; then
            ss -ltnp "sport = :$port" 2>/dev/null | sed 1d || true
        fi
    fi
done
