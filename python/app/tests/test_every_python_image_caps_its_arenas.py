"""Every Python image caps glibc's malloc arenas.

glibc gives a thread that allocates while another does an arena of its own,
up to eight per core the machine shows, and an arena keeps what it has held.
A container sees every core of its node, and a plugin opens a fresh thread
pool per slice: on a many-core node the PDF plugin's page buffers spread over
hundreds of arenas and its memory climbed by a gigabyte a minute with nothing
alive, until the pod was killed. Two arenas held the same work under one
(docs/develop/deployment.md, "Memory"). The variable is read when the process
starts, so it belongs in the image, not in code.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DOCKERFILES = sorted((ROOT / "deploy").glob("Dockerfile.*"))


def _runs_python(text: str) -> bool:
    cmd = [line for line in text.splitlines() if line.startswith("CMD ")]
    return bool(cmd) and re.search(r"uvicorn|python", cmd[-1]) is not None


def test_there_are_python_images():
    assert sum(_runs_python(p.read_text()) for p in DOCKERFILES) >= 6


def test_every_python_image_caps_its_arenas():
    missing = [p.name for p in DOCKERFILES
               if _runs_python(p.read_text())
               and not re.search(r"^ENV MALLOC_ARENA_MAX=2\b",
                                 p.read_text(), re.MULTILINE)]
    assert not missing, f"no MALLOC_ARENA_MAX=2 in {missing}"
