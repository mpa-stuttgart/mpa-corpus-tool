"""End to end: a real host, the real agent binary, and a share on disk.

The suites either side of this one cannot meet in the middle. `cargo test` in
`rust/dir-agent` knows the protocol and has never seen a corpus; `uv run
pytest` knows the corpus and answers its own sockets. What neither of them can
fail on is the seam — a project that is created twice, a permission the host
believes and the agent refuses, a watcher event nobody applies, an inventory
that arrives while the loop that must read it is waiting for a thread.

So this starts a backend on a scratch database, points a freshly built agent at
a fabricated share (`dir_agent_demo.py` — a container and two single
directories, between them every setting the configuration has), and works
through what a person would do with it. Every check prints its own line; the
exit code is the number that failed.

    uv run python tools/e2e_dir_agent.py
    uv run python tools/e2e_dir_agent.py --keep    # leave it running to poke at

Nothing here touches the development instance: its own port, its own SQLite
file, its own blob directory, its own instance name, all under a temporary
directory that is removed at the end.
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "rust" / "dir-agent"

#: How long a change on disk may take to reach the corpus. The agent settles
#: file system events for 400 ms and the host applies them off the loop; ten
#: seconds is not a measurement, it is the point at which something is wrong.
PATIENCE = 10.0


class Failed(AssertionError):
    """One check that did not hold. Collected, not raised to the top: the
    second failure is usually the one that explains the first."""


# --- talking to the host ------------------------------------------------------

class Host:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.http = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method: str, path: str, body=None, raw: bytes | None = None,
             content_type: str = "application/json") -> tuple[int, object]:
        data = raw if raw is not None else (
            json.dumps(body).encode() if body is not None else None)
        request = urllib.request.Request(
            f"{self.base}{path}", data=data, method=method)
        if data is not None:
            request.add_header("content-type", content_type)
        try:
            with self.http.open(request, timeout=30) as answer:
                payload = answer.read()
                status = answer.status
        except urllib.error.HTTPError as err:
            payload, status = err.read(), err.code
        try:
            return status, json.loads(payload)
        except ValueError:
            return status, payload

    def get(self, path: str):
        return self.call("GET", path)[1]

    def login(self, user="admin", password="admin") -> None:
        status, _ = self.call("POST", "/api/auth/login",
                              {"username": user, "password": password})
        if status != 200:
            raise SystemExit(f"cannot sign in ({status})")

    # -- the shapes this script asks about ------------------------------------

    def projects(self) -> dict[str, dict]:
        """By bound path, because that is what a source in the configuration
        is named by. A project that lives here is keyed by its name."""
        out = {}
        for project in self.get("/api/projects")["projects"]:
            source = project["source"]
            out[source["path"] or project["name"]] = project
        return out

    def tree(self, project_id: int) -> dict[str, dict]:
        answer = self.get(f"/api/projects/{project_id}")

        def walk(nodes):
            for node in nodes:
                yield node
                yield from walk(node.get("children") or [])

        return {n["path"]: n for n in walk(answer["tree"])}

    def offers(self) -> dict[str, dict]:
        out = {}
        for source in self.get("/api/project-sources")["sources"]:
            for instance in source.get("instances") or []:
                for offer in instance["roots"]:
                    out[offer["path"]] = offer
        return out


def until(what: str, predicate, patience: float = PATIENCE):
    """Wait for something the watcher has to carry across. Returns the value
    the predicate produced, or raises with what it saw last."""
    deadline = time.monotonic() + patience
    last = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(0.25)
    raise Failed(f"{what} — waited {patience:.0f}s, last saw {last!r}")


# --- the run ------------------------------------------------------------------

class Run:
    def __init__(self, keep: bool):
        self.keep = keep
        self.dir = Path(tempfile.mkdtemp(prefix="mpa-e2e-dir-agent-"))
        self.port = free_port()
        self.host = Host(f"http://127.0.0.1:{self.port}")
        self.share = self.dir / "share"
        self.config = self.dir / "agent.yaml"
        self.backend: subprocess.Popen | None = None
        self.agent: subprocess.Popen | None = None
        self.checks: list[tuple[str, str]] = []

    # -- processes ------------------------------------------------------------

    def build(self) -> None:
        say("building the agent")
        subprocess.run(["cargo", "build", "--release"], cwd=AGENT, check=True,
                       stdout=subprocess.DEVNULL)

    def fabricate(self) -> None:
        say("fabricating the share")
        subprocess.run(
            [sys.executable, str(ROOT / "tools" / "dir_agent_demo.py"),
             "--root", str(self.share), "--config", str(self.config),
             "--host", f"ws://127.0.0.1:{self.port}", "--instance", "e2e",
             "--name", "E2E", "--projects", "2", "--pages", "1"],
            check=True, stdout=subprocess.DEVNULL)

    def start_backend(self) -> None:
        say(f"starting the host on {self.port}")
        env = os.environ | {
            "MPA_PORT": str(self.port),
            "MPA_SQLITE_PATH": str(self.dir / "mpa.db"),
            "MPA_BLOB_DIR": str(self.dir / "blobs"),
            "MPA_DB_BACKEND": "sqlite",
            "MPA_BLOB_BACKEND": "local",
            # No plugins, no scheduler, no reconciliation: this is about the
            # mirror, and an analysis worker would spend a GPU on invented
            # PDFs while it runs.
            "MPA_PLUGINS": "",
            "MPA_ANALYSIS_WORKER": "0",
            "MPA_RECONCILE": "0",
            "MPA_PLUGIN_SECRETS": "dir=e2e-secret",
            "MPA_AUTH_ALLOW_WEAK_ADMIN": "1",
            "MPA_AUTH_ADMIN_USER": "admin",
            "MPA_AUTH_ADMIN_PASSWORD": "admin",
            # The channel's own keepalive, short enough that an idle agent
            # is asked several times while the checks run.
            "MPA_CONNECT_KEEPALIVE": "1",
            # As the image starts it: no pings from the server, the channel
            # keeps itself alive (`channel.KEEPALIVE_S`).
            "UVICORN_WS_PING_INTERVAL": "0",
        }
        self.backend = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "backend.api:app",
             "--host", "127.0.0.1", "--port", str(self.port), "--log-level",
             "warning"],
            cwd=ROOT / "python" / "app", env=env,
            stdout=(self.dir / "backend.log").open("wb"),
            stderr=subprocess.STDOUT)
        until("the host answers", self.answers, patience=60)

    def answers(self) -> bool:
        try:
            urllib.request.urlopen(f"{self.host.base}/api/health", timeout=2)
            return True
        except Exception:      # noqa: BLE001 -- not up yet is the normal case
            return False

    def start_agent(self) -> None:
        say("starting the agent")
        self.agent = subprocess.Popen(
            [str(AGENT / "target" / "release" / "mpa-dir-agent"),
             "--config", str(self.config)],
            env=os.environ | {"MPA_PLUGIN_SECRET": "e2e-secret"},
            stdout=(self.dir / "agent.log").open("ab"),
            stderr=subprocess.STDOUT)

    def restart_agent(self) -> None:
        self.stop(self.agent)
        self.start_agent()

    @staticmethod
    def stop(process: subprocess.Popen | None) -> None:
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()

    def close(self) -> None:
        if self.keep:
            say(f"left running: {self.host.base}, files in {self.dir}")
            return
        self.stop(self.agent)
        self.stop(self.backend)
        if self.checks:
            # A failed run keeps its evidence. Removing the logs a moment after
            # printing where they are is the one thing this script must not do.
            say(f"the share, the database and both logs are in {self.dir}")
            return
        shutil.rmtree(self.dir, ignore_errors=True)

    # -- checks ---------------------------------------------------------------

    def check(self, name: str, body) -> None:
        try:
            body()
        except Failed as err:
            self.checks.append((name, str(err)))
            print(f"  FAIL  {name}\n        {err}")
        except Exception as err:      # noqa: BLE001 -- a broken check is a fail
            self.checks.append((name, repr(err)))
            print(f"  ERROR {name}\n        {err!r}")
        else:
            print(f"  ok    {name}")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def say(text: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {text}")


def ensure(condition, message: str) -> None:
    if not condition:
        raise Failed(message)


# --- what a person would do with it -------------------------------------------

def run_checks(run: Run) -> None:
    host = run.host
    share = run.share

    # 1. What the configuration said should become a project, and what should
    #    not. The container's members and the `auto` single directory arrive by
    #    themselves; the `manual` one waits, and neither the tooling nor the
    #    draft folder a `mirror: false` rule keeps out is offered at all.
    def auto_creates_projects():
        def all_three():
            found = host.projects()
            return found if len(found) >= 3 else None

        projects = until("the auto projects arrive", all_three)
        members = sorted(k for k in projects if k.startswith("vorhaben/"))
        ensure(len(members) == 2, f"expected two container members, got {members}")
        ensure("eingang" in projects, "the auto single directory is not a project")
        ensure("archiv" not in projects,
               "the manual directory made itself a project")
        ensure(not any("_entwurf" in k or ".git" in k for k in projects),
               f"something excluded became a project: {sorted(projects)}")

    run.check("a directory that asks for a project gets one", auto_creates_projects)

    def manual_waits_and_can_be_taken():
        offers = host.offers()
        ensure(offers["archiv"]["create"] == "manual",
               f"archiv is not offered as manual: {offers['archiv']}")
        ensure(offers["archiv"]["bound_project_id"] is None,
               "archiv is bound and should not be")
        ensure("archiv" not in [o for o in offers if "_entwurf" in o],
               "the excluded folder is offered")
        status, project = host.call("POST", "/api/projects", {
            "name": "Archiv von Hand",
            "source": {"plugin": "dir", "instance": "e2e", "path": "archiv"}})
        ensure(status == 200, f"binding archiv by hand failed: {status} {project}")
        until("the bound archive lists its files",
              lambda: len(host.tree(project["id"])) >= 3)

    run.check("an offer that waits to be picked can be taken", manual_waits_and_can_be_taken)

    # 2. The tree of a mirrored project is the directory, and the bytes come
    #    from the holder when somebody opens a file.
    def the_tree_is_the_directory():
        path, project = next((k, v) for k, v in host.projects().items()
                             if k.startswith("vorhaben/"))
        folder = share / "dev-freigabe" / path.split("/", 1)[1]
        on_disk = {p.relative_to(folder).as_posix()
                   for p in folder.rglob("*") if p.is_file()}
        tree = until("the listing arrives", lambda: host.tree(project["id"]))
        mirrored = {k for k, n in tree.items() if not n["is_folder"]}
        ensure(mirrored == on_disk,
               f"listing differs: only here {mirrored - on_disk},"
               f" only on disk {on_disk - mirrored}")

    run.check("a mirrored tree is what is in the directory", the_tree_is_the_directory)

    def bytes_come_from_the_holder():
        path, project = next((k, v) for k, v in host.projects().items()
                             if k.startswith("vorhaben/"))
        folder = share / "dev-freigabe" / path.split("/", 1)[1]
        name, node = next((k, n) for k, n in host.tree(project["id"]).items()
                          if k.endswith(".csv") or k.endswith(".md"))
        status, payload = host.call("GET", f"/api/content/{node['id']}")
        ensure(status == 200, f"reading the file failed: {status}")
        ensure(payload == (folder / name).read_bytes(),
               "the bytes the host served are not the bytes on disk")

    run.check("the bytes come from the holder when asked", bytes_come_from_the_holder)

    # 3. The three permissions, one directory each.
    def read_only_refuses_everything():
        project = host.projects()["archiv"]
        ensure(project["source"]["permissions"] == [],
               f"archiv is not read-only: {project['source']}")
        tree = host.tree(project["id"])
        node = next(n for n in tree.values() if not n["is_folder"])
        ensure(not node["can_rename"] and not node["can_delete"],
               "a read-only mirror offers its nodes for editing")
        status, _ = host.call("PATCH", f"/api/files/{node['id']}",
                              {"name": "anders.pdf"})
        ensure(status == 409, f"a rename was not refused: {status}")
        status, _ = host.call("DELETE", f"/api/files/{node['id']}")
        ensure(status == 409, f"a delete was not refused: {status}")
        status, _ = host.call("PUT", f"/api/projects/{project['id']}/files/neu.txt",
                              raw=b"x", content_type="text/plain")
        ensure(status == 409, f"an upload was not refused: {status}")

    run.check("a read-only directory refuses all three", read_only_refuses_everything)

    def upload_only_allows_one_of_three():
        project = host.projects()["eingang"]
        ensure(project["source"]["permissions"] == ["upload"],
               f"eingang allows the wrong things: {project['source']}")
        status, node = host.call(
            "PUT", f"/api/projects/{project['id']}/files/posteingang/neu.txt",
            raw=b"hallo", content_type="text/plain")
        ensure(status == 200, f"the upload was refused: {status} {node}")
        landed = share / "dev-eingang" / "posteingang" / "neu.txt"
        ensure(landed.read_bytes() == b"hallo",
               f"the upload did not reach the disk at {landed}")
        # Having one permission does not imply the others.
        ensure(not node["can_rename"] and not node["can_delete"],
               "upload-only drew a rename or a delete")
        status, _ = host.call("PATCH", f"/api/files/{node['id']}", {"name": "x.txt"})
        ensure(status == 409, f"a rename was not refused: {status}")
        status, _ = host.call("DELETE", f"/api/files/{node['id']}")
        ensure(status == 409, f"a delete was not refused: {status}")

    run.check("upload-only allows exactly the upload", upload_only_allows_one_of_three)

    def write_through_reaches_the_disk():
        path, project = next((k, v) for k, v in host.projects().items()
                             if k.startswith("vorhaben/"))
        folder = share / "dev-freigabe" / path.split("/", 1)[1]
        name, node = next((k, n) for k, n in host.tree(project["id"]).items()
                          if k.endswith(".md") or k.endswith(".txt"))

        status, renamed = host.call("PATCH", f"/api/files/{node['id']}",
                                    {"name": "umbenannt.md"})
        ensure(status == 200, f"the rename was refused: {status} {renamed}")
        moved = folder / Path(name).parent / "umbenannt.md"
        ensure(moved.exists(), f"the file did not move on disk (looked at {moved})")
        ensure(not (folder / name).exists(), "the old name is still on disk")

        status, _ = host.call("DELETE", f"/api/files/{renamed['id']}")
        ensure(status == 200, f"the delete was refused: {status}")
        ensure(not moved.exists(), "the file is still on disk after a delete")
        until("the row is gone",
              lambda: "umbenannt.md" not in
              {Path(k).name for k in host.tree(project["id"])})

    run.check("a rename and a delete reach the disk", write_through_reaches_the_disk)

    # 4. The watcher: what changes on the share, without anybody asking.
    def a_new_file_appears():
        path, project = next((k, v) for k, v in host.projects().items()
                             if k.startswith("vorhaben/"))
        folder = share / "dev-freigabe" / path.split("/", 1)[1]
        (folder / "spaeter.csv").write_bytes(b"Probe;Rm\nA;512\n")
        node = until("the new file is mirrored",
                     lambda: host.tree(project["id"]).get("spaeter.csv"))
        ensure(node["content_type"] == "text/csv",
               f"the type is a property of the file: {node['content_type']}")

    run.check("a file put on the share appears by itself", a_new_file_appears)

    def a_deleted_file_disappears():
        path, project = next((k, v) for k, v in host.projects().items()
                             if k.startswith("vorhaben/"))
        folder = share / "dev-freigabe" / path.split("/", 1)[1]
        (folder / "spaeter.csv").unlink()
        until("the removed file leaves the corpus",
              lambda: "spaeter.csv" not in host.tree(project["id"]))

    run.check("a file taken off the share leaves the corpus", a_deleted_file_disappears)

    def a_removed_folder_takes_its_files():
        # The one case a deletion by name cannot carry: the platform is told a
        # folder is gone and knows nothing about what was below it, so the
        # agent answers with a complete listing instead.
        path, project = next((k, v) for k, v in host.projects().items()
                             if k.startswith("vorhaben/"))
        folder = share / "dev-freigabe" / path.split("/", 1)[1]
        (folder / "wegfall").mkdir(exist_ok=True)
        (folder / "wegfall" / "eins.txt").write_bytes(b"1")
        (folder / "wegfall" / "zwei.txt").write_bytes(b"2")
        until("the folder is mirrored",
              lambda: "wegfall/zwei.txt" in host.tree(project["id"]))
        shutil.rmtree(folder / "wegfall")
        until("everything below the folder is gone",
              lambda: not any(k.startswith("wegfall")
                              for k in host.tree(project["id"])))

    run.check("a removed folder takes its files with it", a_removed_folder_takes_its_files)

    def a_new_directory_becomes_a_project():
        made = share / "dev-freigabe" / "vorhaben-spaet"
        made.mkdir()
        (made / "bericht.txt").write_bytes(b"spaet\n")
        project = until("the new directory becomes a project",
                        lambda: host.projects().get("vorhaben/vorhaben-spaet"))
        until("and lists what is in it",
              lambda: "bericht.txt" in host.tree(project["id"]))

    run.check("a directory made on the share becomes a project",
              a_new_directory_becomes_a_project)

    # 5. A person's no is remembered, and can be taken back.
    def a_deleted_project_stays_deleted():
        project = host.projects()["vorhaben/vorhaben-spaet"]
        status, _ = host.call("DELETE", f"/api/projects/{project['id']}")
        ensure(status == 200, f"the project could not be deleted: {status}")
        on_disk = share / "dev-freigabe" / "vorhaben-spaet" / "bericht.txt"
        ensure(on_disk.exists(), "deleting the project deleted somebody's file")

        run.restart_agent()
        until("the agent is back", lambda: host.offers().get("vorhaben/vorhaben-spaet"))
        time.sleep(2)      # long enough for an adoption to have happened
        ensure("vorhaben/vorhaben-spaet" not in host.projects(),
               "the deleted project came back on the next connect")
        ensure(host.offers()["vorhaben/vorhaben-spaet"]["declined"] is True,
               "the refusal was not recorded")

    run.check("a deleted project is not made again", a_deleted_project_stays_deleted)

    def binding_by_hand_takes_the_refusal_back():
        status, project = host.call("POST", "/api/projects", {
            "name": "Spaet, von Hand",
            "source": {"plugin": "dir", "instance": "e2e",
                       "path": "vorhaben/vorhaben-spaet"}})
        ensure(status == 200, f"binding it again failed: {status} {project}")
        until("it lists its files again",
              lambda: "bericht.txt" in host.tree(project["id"]))
        ensure(host.offers()["vorhaben/vorhaben-spaet"]["declined"] is False,
               "the refusal is still recorded after binding by hand")

    run.check("binding it by hand takes the refusal back",
              binding_by_hand_takes_the_refusal_back)

    # 6. A directory that stops being offered.
    def a_withdrawn_directory_keeps_its_files():
        project = host.projects()["vorhaben/vorhaben-spaet"]
        before = len(host.tree(project["id"]))
        (share / "dev-freigabe" / "vorhaben-spaet").rename(
            share / "dev-freigabe" / "vorhaben-anders")
        until("the offer is withdrawn",
              lambda: host.get(f"/api/projects/{project['id']}")
              ["project"]["source"]["offered"] is False)
        source = host.get(f"/api/projects/{project['id']}")["project"]["source"]
        ensure(source["connected"] is True,
               "a withdrawn directory read as a disconnected agent")
        ensure(source["permissions"] == [],
               f"a directory nobody offers still permits {source['permissions']}")
        ensure(len(host.tree(project["id"])) == before,
               "the files of a withdrawn directory were removed")

    run.check("a withdrawn directory keeps its files and takes nothing new",
              a_withdrawn_directory_keeps_its_files)

    def the_renamed_directory_is_offered_as_new():
        until("the renamed directory is offered",
              lambda: host.offers().get("vorhaben/vorhaben-anders"))
        project = until("and becomes a project of its own",
                        lambda: host.projects().get("vorhaben/vorhaben-anders"))
        until("with the files in it",
              lambda: "bericht.txt" in host.tree(project["id"]))

    run.check("the directory under its new name is a new offer",
              the_renamed_directory_is_offered_as_new)

    # 7. Not reachable is not gone.
    def an_agent_that_leaves_takes_nothing():
        path, project = next((k, v) for k, v in host.projects().items()
                             if k.startswith("vorhaben/"))
        before = len(host.tree(project["id"]))
        run.stop(run.agent)
        until("the host notices the agent is away",
              lambda: host.get(f"/api/projects/{project['id']}")
              ["project"]["source"]["connected"] is False)
        source = host.get(f"/api/projects/{project['id']}")["project"]["source"]
        ensure(source["offered"] is None,
               f"an absent agent answered whether it offers: {source['offered']}")
        ensure(len(host.tree(project["id"])) == before,
               "a disconnected agent emptied its project")
        status, _ = host.call("PUT", f"/api/projects/{project['id']}/files/x.txt",
                              raw=b"x", content_type="text/plain")
        ensure(status == 409, f"a write to an absent holder was not refused: {status}")
        run.start_agent()
        until("and it comes back",
              lambda: host.get(f"/api/projects/{project['id']}")
              ["project"]["source"]["connected"] is True)

    run.check("an agent that leaves takes nothing with it",
              an_agent_that_leaves_takes_nothing)

    # 8. A share of more than one listing message survives a restart, a file
    #    opened meanwhile arrives, and an agent with nothing to report reads
    #    nothing. Each of the three failed on 2026-10-04: the last message of
    #    a listing was taken for all of it, the watcher took the agent's own
    #    reads for changes, and the bytes queued behind both.
    def a_big_share_survives_a_restart():
        path, project = next((k, v) for k, v in host.projects().items()
                             if k.startswith("vorhaben/"))
        # Into the watched folder itself: files written into a folder made a
        # moment earlier can beat inotify's watch on it, and are then only
        # seen by the next listing — true, but not what this check is about.
        folder = share / "dev-freigabe" / path.split("/", 1)[1]
        for n in range(1200):
            (folder / f"wert-{n:04d}.csv").write_text(f"Probe;Rm\nA;{n}\n")
        before = until(
            "the 1 200 files arrive",
            lambda: (lambda t: t if sum(k.startswith("wert-") for k in t)
                     == 1200 else None)(host.tree(project["id"])),
            patience=60)
        ids = {k: n["id"] for k, n in before.items()}

        run.restart_agent()
        name = "wert-0007.csv"
        status, payload = until(
            "a file opens while the agent lists",
            lambda: (lambda r: r if r[0] == 200 else None)(
                host.call("GET", f"/api/content/{ids[name]}")),
            patience=30)
        ensure(payload == (folder / "wert-0007.csv").read_bytes(),
               "the bytes served during the listing are not the file's")
        until("the agent is back",
              lambda: host.get(f"/api/projects/{project['id']}")
              ["project"]["source"]["connected"] is True)
        time.sleep(3)      # long enough for the listing to have been applied
        after = {k: n["id"] for k, n in host.tree(project["id"]).items()}
        ensure(after == ids,
               f"the restart moved the tree: {len(set(ids) - set(after))} gone,"
               f" {sum(after.get(k) != v for k, v in ids.items())} with new ids")

    run.check("a share of 1 200 more files survives a restart, ids and all",
              a_big_share_survives_a_restart)

    def an_idle_agent_reads_nothing():
        io = Path(f"/proc/{run.agent.pid}/io")
        if not io.exists():
            say("no /proc here — skipping the idle check")
            return

        def read_so_far() -> int:
            fields = dict(line.split(": ") for line in io.read_text().splitlines())
            return int(fields["rchar"])

        time.sleep(2)
        start = read_so_far()
        time.sleep(3)
        moved = read_so_far() - start
        ensure(moved < 1_000_000,
               f"an agent with nothing to report read {moved} bytes in 3 s")

    run.check("an agent with nothing to report reads nothing",
              an_idle_agent_reads_nothing)

    def a_quiet_agent_is_asked_and_kept():
        def connected_at():
            instances = run.host.get("/api/admin/connections")["instances"]
            return [i["connected_at"] for i in instances
                    if i["instance_id"] == "e2e"]

        before = connected_at()
        ensure(before, "the agent is not connected")
        time.sleep(5)      # five keepalive rounds of a silent agent
        ensure(connected_at() == before,
               f"the agent was reconnected: {before} -> {connected_at()}")
        log = (run.dir / "backend.log").read_text(errors="replace")
        ensure("said nothing" not in log,
               "the host took a quiet agent for a dead one")

    run.check("a quiet agent is asked and kept", a_quiet_agent_is_asked_and_kept)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true",
                        help="leave the host, the agent and the share running")
    parser.add_argument("--no-build", action="store_true",
                        help="use the agent binary that is already built")
    args = parser.parse_args()

    run = Run(args.keep)
    try:
        if not args.no_build:
            run.build()
        run.fabricate()
        run.start_backend()
        run.host.login()
        run.start_agent()
        print()
        run_checks(run)
    finally:
        print()
        failed = len(run.checks)
        say(f"{failed} failed" if failed else "everything held")
        run.close()
    return len(run.checks)


if __name__ == "__main__":
    raise SystemExit(main())
