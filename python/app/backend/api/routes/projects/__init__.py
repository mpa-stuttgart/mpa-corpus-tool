"""Routes: /api/projects/* and /api/files/* — the project and its file tree.

A project is the unit of work: a name, a description, and a MULTI-LEVEL tree of
files below it. One of those files may be the project's primary — what the
surface opens, and whose extracted metadata is read as the project's. Folders
are file rows without bytes, so the tree has one kind of node and the routes
below have one kind of parenthood to move around.

Where bytes go is already a decision and not a constant: an upload asks
`mpa_corpus.storage` which provider takes a file of this type and size, and
records the answer in `storage_plugin`. Today exactly one provider is
registered and the answer is always the same — stage 4 registers plugins beside
it and the routes here do not change.

Who sees a project and who may change it is its GROUP's business
(2026-10-14, `backend.data.access`): the members of the group read it, the
group's admins change it (create, rename, delete, scope, share), a write share
adds its files to what one may change, the global admin does everything. Every
write asks `deps.require_project` for the level it needs; a project one may not
see answers 404, as if it did not exist.

The upload deliberately does no analysis. It stores the bytes, writes the row,
and returns — the analysis worker discovers a file the derivation has not seen
yet and picks it up (mpa_corpus.scheduler). Nothing here touches an LLM.

The routes are split by topic into the modules of this package. All of them
register on one router (`_common.router`), and the modules are imported here
in the order their routes were declared, so every URL and the order they match
in stay as they were. Every name of every module is re-exported, so
`backend.api.routes.projects.<name>` keeps answering.
"""
from __future__ import annotations

from . import (_common, aspects, manage, shares, folders,  # noqa: I001
               archive, upload)

_MODULES = (_common, aspects, manage, shares, folders, archive, upload)
_MODULE_NAMES = {m.__name__.rsplit(".", 1)[-1] for m in _MODULES}
_ADMISSION = ("require_admin", "require_machine", "require_project",
              "require_user")

for _module in _MODULES:
    globals().update({name: value for name, value in vars(_module).items()
                      if not name.startswith("__")
                      and name not in _MODULE_NAMES
                      and name not in _ADMISSION})

# The real admission checks, on the package: `_common` reads them here at
# call time, so whoever replaces one here replaces it for every route.
from backend.api.deps import (require_admin, require_machine,  # noqa: E402,F401
                              require_project, require_user)
