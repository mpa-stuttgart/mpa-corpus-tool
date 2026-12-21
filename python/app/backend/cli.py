"""Command-line entry point of the backend.

`uv run serve` (or `python -m backend`) starts the local development server in
watch mode. Host/port/reload can be overridden via env:
  MPA_BIND_HOST  (default 127.0.0.1; not MPA_HOST, which is the address a
                 plugin calls the host back on)
  MPA_PORT       (default 8040)
  MPA_RELOAD     (default 1; set to 0 to run without watch)

Both entry points read a `.env` in the project root before starting (gitignored)
— put local overrides there, e.g. MPA_OLLAMA_BASE. Variables already set in the
shell take precedence (the `.env` does not overwrite them).
"""
from __future__ import annotations

import os
from pathlib import Path

# The repository root, where the .env sits — four levels above this file
# (python/app/backend/cli.py -> backend -> app -> python -> root). The
# application's manifest lives in python/app, the .env does not.
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _load_dotenv(path: Path | None = None) -> None:
    """Minimal .env loader without a dependency: KEY=VALUE per line, `#` comments
    and blank lines are skipped, surrounding quotes removed. Only sets variables
    that are not in the environment yet (the shell env takes precedence)."""
    env_file = path or _PROJECT_ROOT / ".env"
    if not env_file.is_file():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


#: What the watcher watches: the application and the engine, by absolute path.
#: It used to be the relative `["backend"]`, which stopped being a directory
#: when the packaging moved the application into python/app — uvicorn then
#: warned once and watched the REPOSITORY ROOT instead, so a vite build or an
#: npm install restarted the API server.
_WATCHED = [
    Path(__file__).resolve().parent,                                 # backend
    _PROJECT_ROOT / "python" / "corpus-pipeline" / "src" / "mpa_corpus",
]


def serve() -> None:
    """Start uvicorn with the FastAPI app (watching the application and the
    engine). A plugin's python code is deliberately not watched — a plugin is
    mounted at startup, so changing one is a restart, not a reload.

    Shutdown is BOUNDED (`MPA_SHUTDOWN_TIMEOUT`, ten seconds). Without a bound,
    uvicorn waits for every open connection to close, and an agent that dialled
    in over a WebSocket (`/api/connect/{plugin_id}`) never closes one — it is
    supposed to stay. The symptom is the worst kind of hang: the port keeps
    listening, the worker is gone, every request queues in the backlog, and
    nothing in the log says why. That is true of a deploy as much as of a
    reload, so the bound is here and not only in `dev`.

    No WebSocket pings from the server (`ws_ping_interval=0`, in the image
    `UVICORN_WS_PING_INTERVAL=0`): the one socket it serves is an agent's, and
    that channel keeps itself alive, counting silence only while the host
    reads (`channel.KEEPALIVE_S`). uvicorn's pong deadline ran on while the
    host held the socket on purpose and closed it as dead."""
    import uvicorn

    _load_dotenv()
    host = os.environ.get("MPA_BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("MPA_PORT", "8040"))
    reload = os.environ.get("MPA_RELOAD", "1") not in ("0", "false", "False")
    grace = int(os.environ.get("MPA_SHUTDOWN_TIMEOUT", "10"))
    uvicorn.run("backend.api:app", host=host, port=port, reload=reload,
                timeout_graceful_shutdown=grace, ws_ping_interval=0,
                reload_dirs=[str(p) for p in _WATCHED if p.is_dir()])


def dev() -> None:
    """Local development server without configuration: forces SQLite +
    file-based blob access and then starts `serve()`.

    Unlike `serve`, `dev` overrides the backend choice hard onto the local
    defaults — even when MPA_DB_BACKEND=postgres or MPA_BLOB_BACKEND=s3 is
    still set in the shell from ops work. That way `uv run dev` needs no further
    env. Custom paths (MPA_SQLITE_PATH, MPA_BLOB_DIR) are kept as long as they
    point locally. The matching `npm run dev` proxies /api to 127.0.0.1:8040 by
    default (see web/vite.config.ts)."""
    os.environ["MPA_DB_BACKEND"] = "sqlite"
    os.environ["MPA_BLOB_BACKEND"] = "local"
    # A plugin's browser module is a build product, rebuilt in a watch loop
    # under an unchanged manifest — so in development it is never answered from
    # the host's cache or with a 304, or "save, refresh, look" would show the
    # bundle from before the edit (backend/api/routes/plugins.py). setdefault:
    # an explicit 0 in the shell still wins.
    os.environ.setdefault("MPA_PLUGIN_UI_NOCACHE", "1")
    print("dev: local mode (SQLite + file-based reports), "
          f"watching 127.0.0.1:{os.environ.get('MPA_PORT', '8040')}",
          flush=True)
    serve()
