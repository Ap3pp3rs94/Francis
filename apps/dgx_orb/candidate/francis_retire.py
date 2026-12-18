"""Retire a single explicitly confirmed business after checking local storage.

Plan writers and Workspace decision writers obtain the workspace lock before
any decision lock. The map of business names is the sole membership record.
"""

import hashlib
import os
import re

from francis_workspace import CHANGED, _commit, _filename, _load, _locked, digest, require
import francis_baseline_store as comparison_store

SUPPORTS_HANDOFFS = True

_EMPTY = "Remove all local commitments before deleting this workspace."
_MEMORY = "Forget the saved and pending decisions in this workspace first."
_COMPARISON = "Forget the saved 30-day comparison in this workspace first."
_PENDING = "An incomplete save needs review. The workspace was kept."


def _present(fd, name):
    if fd is None:
        return False
    try:
        os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True  # unexpected entries, including dangling links, block deletion


def retire(workspace, view):
    require(type(view) is dict, CHANGED)
    scope = view.get("scope")
    require(
        type(scope) is str and re.fullmatch(r"org-[0-9a-f]{20}", scope),
        "Only a named business workspace can be deleted.",
    )
    require(
        view.get("live") is False
        and view.get("state") == "current"
        and type(view.get("name")) is str
        and view.get("coverage") == {},
        CHANGED,
    )
    require(view.get("cases") == [] and view.get("open") == [] and view.get("items") == {}, _EMPTY)
    require(view.get("key") == digest([scope, "current", []]), CHANGED)

    with _locked(workspace.root, edit=True) as fd:
        names = _load(fd, None)
        require(names.get(scope) == view["name"], CHANGED)
        require(not _load(fd, scope), _EMPTY)
        require(getattr(comparison_store, "SUPPORTS_HANDOFFS", False), "Reopen Francis before removing this workspace.")
        comparison_store._guard_handoffs(fd, scope)
        comparison, pending = comparison_store._paths(scope)
        require(not _present(fd, pending), _PENDING)
        require(not _present(fd, comparison), _COMPARISON)
        from francis_scenario_store import paths as scenarios

        for name in scenarios(scope):
            require(not _present(fd, name), "Forget the saved scenario before removing this workspace.")
        from francis_moments import paths

        for name in paths(scope):
            require(not _present(fd, name), "Forget saved moments before removing this workspace.")
        from francis_room import paths as chat_paths

        for name in chat_paths(scope):
            require(not _present(fd, name), "Forget saved exchanges in Workspace chat before removing this workspace.")
        filename = _filename(scope)
        for name in (filename, _filename(None)):
            require(not _present(fd, "." + name + ".new"), _PENDING)
        with _locked(workspace.memory.root, edit=True) as memory:
            # ShadowStore removes its file on the final forget. No decision
            # contents need to be opened or parsed to establish absence.
            shadow = "shadow-" + hashlib.sha256(scope.encode()).hexdigest() + ".json"
            require(not _present(memory, shadow), _MEMORY)
            require(not _present(memory, "." + shadow + ".tmp"), _PENDING)
            if _present(fd, filename):
                # Older builds persisted an empty plan after the last removal.
                # Missing and empty have the same meaning, even on interrupted save.
                os.unlink(filename, dir_fd=fd)
            del names[scope]
            _commit(fd, None, names)
