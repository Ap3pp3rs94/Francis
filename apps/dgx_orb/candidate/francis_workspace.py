"""Read a scoped plan, take an explicit decision and rehearse absence on this DGX."""

import fcntl
import hashlib
import json
import os
from contextlib import ExitStack, contextmanager
from datetime import date
from pathlib import Path
import re
import secrets
import stat
import time

import francis_council as council
import francis_coverage as coverage
import francis_decisions as decisions
from francis_horizon import read_board, forecast, MAX_CASES, MAX_LINKS
from francis_shadow import ShadowStore, _open_root

BOARDS = {"default": "Hermes board", "artcraft-repairs": "ArtCraft repairs"}
BASE = {**BOARDS, "personal": "Personal"}
OWNERS = {"": "Unconfirmed", "self": "I cover this", "delegate": "Delegate confirmed"}
STATES = {"queued": "Planned", "blocked": "Blocked", "running": "In progress", "done": "Done"}
CHANGED = "The evidence changed. Refresh and review the current record."
TIME_CONFLICT = "A saved record is dated in the future. Check the clock before deciding."
_UNREADABLE = "Private plan unavailable. Check storage before trying again."


def require(ok, text=_UNREADABLE):
    if not ok:
        raise ValueError(text)


def clean(value, size):
    require(
        type(value) is str and 0 < len(value.strip()) <= size and value.isprintable(),
        f"Use 1 to {size} characters on one line.",
    )
    return value.strip()


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def validate(rows, index=False):
    require(isinstance(rows, dict) and len(rows) <= (24 if index else 120))
    labels = {s.casefold() for s in BASE.values()}
    for key, r in rows.items():
        require(re.fullmatch(("org" if index else "local") + "-[0-9a-f]{20}", key))
        if index:
            require(clean(r, 30) == r and r.casefold() not in labels, "Use a different workspace name.")
            labels.add(r.casefold())
        else:
            require(set(r) == {"title", "owner", "due", "status", "depends", "change"})
            require(clean(r["title"], 100) == r["title"] and r["status"] in STATES and r["owner"] in OWNERS)
            require(type(r["depends"]) is list and len(r["depends"]) <= 1 and key not in r["depends"])
            for parent in r["depends"]:
                require(re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", parent))
            require(re.fullmatch("[0-9a-f]{24}", r["change"]))
            if r["due"]:
                require(date.fromisoformat(r["due"]).isoformat() == r["due"], "Use YYYY-MM-DD.")
            else:
                require(r["due"] == "")
    return rows


def _filename(scope):
    return "workspaces.json" if scope is None else "plan-" + digest(scope) + ".json"


def _unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


@contextmanager
def _locked(root, *, edit=False, create=False):
    """Lock the existing private plan directory for one complete operation."""
    fd = None
    try:
        fd = _open_root(root, create)
        if fd is not None:
            fcntl.flock(fd, (fcntl.LOCK_EX if edit else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        yield fd
    except BlockingIOError:
        raise ValueError("Workspace is busy. Try again.") from None
    except OSError as exc:
        raise ValueError(_UNREADABLE) from exc
    finally:
        if fd is not None:
            os.close(fd)


def _load(fd, scope):
    if fd is None:
        return {}
    try:
        raw = os.open(_filename(scope), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
    except FileNotFoundError:
        return {}
    with os.fdopen(raw, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.geteuid()
            and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == 0o600
            and 0 < info.st_size <= 262144
        )
        try:
            payload = stream.read(262145)
            require(len(payload) == info.st_size)
            data = json.loads(payload, object_pairs_hook=_unique)
            require(
                type(data) is dict
                and set(data) == {"format", "scope", "rows"}
                and data["format"] == "francis.plans.1"
                and data["scope"] == scope
            )
            return validate(data["rows"], scope is None)
        except (TypeError, KeyError, ValueError, RecursionError):
            raise ValueError(_UNREADABLE) from None


def _commit(fd, scope, rows):
    name = _filename(scope)
    validate(rows, scope is None)
    if not rows and scope is not None and scope not in BASE:
        # The absence of a per-business plan is its canonical empty state.
        os.unlink(name, dir_fd=fd)
        os.fsync(fd)
        return
    payload = json.dumps(dict(format="francis.plans.1", scope=scope, rows=rows), ensure_ascii=False).encode()
    require(len(payload) <= 262144)
    temp = "." + name + ".new"
    try:
        info = os.stat(temp, dir_fd=fd, follow_symlinks=False)
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.geteuid()
            and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == 0o600
        )
        os.unlink(temp, dir_fd=fd)
    except FileNotFoundError:
        pass
    raw = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(raw, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(temp, dir_fd=fd)
        except FileNotFoundError:
            pass


@contextmanager
def plan(root, scope, *, edit=False, expected_name=None):
    """Recheck business membership inside the same lock that commits the write."""
    with _locked(root, edit=edit, create=edit) as fd:
        if scope is not None and scope not in BASE:
            names = _load(fd, None)
            require(scope in names and (expected_name is None or names[scope] == expected_name), CHANGED)
        rows = _load(fd, scope)
        before = digest(rows)
        yield rows
        if edit and digest(rows) != before:
            _commit(fd, scope, rows)


def _proposal_record(row):
    """Decode only our tagged revisions. Legacy v1 rows are never rewritten on read."""
    encoded = row["revision"]
    request = {}
    if encoded.startswith("p3:"):
        prefix, _, value = encoded.rpartition(":")
        if not re.fullmatch("[a-f0-9]{32}", value):
            return row.copy()
        encoded = "p2:" + prefix[3:]
        request["request"] = value
    stamp = re.fullmatch(r"p2:([a-f0-9]{64}):([a-f0-9]{64}):([a-f0-9]{64})", encoded)
    if not stamp:
        return row.copy()
    revision, basis, binding = stamp.groups()
    return dict(row, revision=revision, basis=basis, binding=binding, **request)


def _stamp(tip):
    # V1 already allows opaque revisions up to 256 characters. No parallel
    # index, user text, schema migration or change to the immutable record.
    fields = ":".join(tip[k] for k in ("revision", "basis", "binding"))
    return "p3:" + fields + ":" + tip["request"] if tip.get("request") else "p2:" + fields


def decision_basis(view, key, recommendation, reason):
    # Freeze a proposal against the evidence that could change this decision.
    relevant = {key}
    todo = [key]
    while todo:
        row = view["items"].get(todo.pop(), {})
        for parent in row.get("depends", ()):
            if parent not in relevant:
                relevant.add(parent)
                todo.append(parent)
    facts = [
        view["scope"],
        sorted((p, view["items"].get(p, {}).get("revision")) for p in relevant),
        recommendation,
        reason,
    ]
    notes = view.get("coverage", {})
    versions = sorted(
        (k, notes[k]["change"])
        for k in relevant
        if k in notes and view["items"].get(k, {}).get("coverage_state") == "current"
    )
    return (facts, versions), digest([facts, versions])


def covers_due(case, decision, today):
    """A planning choice made before the due day is not the due-day decision."""
    due = case.get("due")
    if not due or case.get("owner") != "self" or due > today.isoformat():
        return True
    return date.fromtimestamp(decision["decided_at"]).isoformat() >= due


class _ProposalWrite(ShadowStore):
    """One guarded write. No shared flags or re-entrant exclusive locks."""

    def __init__(self, root, verify):
        super().__init__(root)
        self.verify = verify

    @contextmanager
    def _session(self, scope, *, write=False, create=False):
        require(write, CHANGED)
        # The shared plan lock also protects the business index. Take the
        # coverage lock before the decision lock, including for a first note.
        with ExitStack() as locks:
            root = self.root.parent
            fd = locks.enter_context(_locked(root, create=True))
            require(scope in BASE or scope in _load(fd, None), CHANGED)
            if scope in BOARDS:
                locks.enter_context(coverage._locked(root / "coverage", scope, create=True))
            rows = locks.enter_context(super()._session(scope, write=True, create=create))
            previous = [_proposal_record(r) for r in rows]
            yield rows
            # The transaction still holds every local lock. Recheck against
            # pre-write guidance and a fresh reading before ShadowStore writes.
            # An external Hermes board is read-only here, never locked for edit.
            self.verify(previous)


class _WorkspaceMemory(ShadowStore):
    """Business decision writes hold the membership lock through the commit."""

    @contextmanager
    def _session(self, scope, *, write=False, create=False, expected_name=None):
        if write and (scope not in BASE or expected_name is not None):
            with plan(self.root.parent, None) as names:
                name = BASE.get(scope, names.get(scope))
                require(name is not None and (expected_name is None or name == expected_name), CHANGED)
                with super()._session(scope, write=True, create=create) as rows:
                    yield rows
        else:
            with super()._session(scope, write=write, create=create) as rows:
                yield rows

    def history(self, scope):
        return [_proposal_record(r) for r in super().history(scope)]

    def begin(self, scope, case_id, revision, title, recommendation, reason, verify=None):
        target = _ProposalWrite(self.root, verify) if verify else self
        row = ShadowStore.begin(target, scope, case_id, revision, title, recommendation, reason)
        return _proposal_record(row)

    def decide(self, scope, id, revision, choice, reason="", principle="", *, expected_version=None, verify=None):
        target = _ProposalWrite(self.root, verify) if verify else self
        row = ShadowStore.decide(
            target, scope, id, revision, choice, reason, principle, expected_version=expected_version
        )
        return _proposal_record(row)

    def _edit(self, *args, **kwargs):
        return _proposal_record(super()._edit(*args, **kwargs))


def _board_link(item):
    """A local plan's external prerequisite must survive only its own lifetime.

    Encode it inside the existing single dependency field. Keep ordinary IDs
    readable where space permits. Older readers see a missing prerequisite.
    """
    source = item.get("source_key")
    require(
        source and re.fullmatch("[0-9a-f]{24}", source),
        "The prerequisite has no verified creation date. Choose another or refresh.",
    )
    token = "hermes1:" + source
    name = token + ":" + item["id"]
    return name if len(name) <= 128 else token


class Workspace:
    def __init__(self, home=None, root=None):
        self.home = Path(home or Path.home())
        self.root = Path(root or self.home / ".local/share/francis/home").absolute()
        self.memory = _WorkspaceMemory(self.root / "decisions")

    def scopes(self):
        with plan(self.root, None) as names:
            return {**BASE, **names}

    def create(self, name):
        key = "org-" + secrets.token_hex(10)
        with plan(self.root, None, edit=True) as names:
            require(len(names) < 24, "Workspace limit reached.")
            require(key not in names, CHANGED)
            names[key] = clean(name, 30)
        return key

    def retire(self, view):
        """Remove one explicitly confirmed, empty, named business workspace."""
        from francis_retire import retire

        retire(self, view)

    def correct_decision(self, view, entry, choice, reason):
        """Replace private wording, retaining the original advice, date and consent.

        The source may have been archived. Never use a task ID or a group
        position as authority to change a particular historical entry.
        """
        from francis_shadow import _correct_record, _lookup

        require(
            type(view) is dict
            and type(view.get("scope")) is str
            and type(view.get("name")) is str
            and type(view.get("key")) is str
            and type(entry) is dict
            and entry.get("scope") == view["scope"]
            and type(entry.get("version")) is int
            and entry.get("choice")
            and entry.get("superseded") is False,
            CHANGED,
        )
        current = self.fresh(view)
        # Verify the decoded record inside the transaction but mutate the
        # stored row, keeping its encoded source and request stamp verbatim.
        with self.memory._session(current["scope"], write=True, expected_name=current["name"]) as rows:
            row = _lookup(rows, entry.get("id"), entry["version"])
            displayed = _proposal_record(row)
            require(displayed == entry and all(type(v) is type(entry[k]) for k, v in displayed.items()), CHANGED)
            saved = _proposal_record(_correct_record(row, choice, reason))
        return saved

    def forget_decision(self, view, entries):
        """Forget all occurrences of one explicitly confirmed repeated decision."""
        from francis_decisions import group_rows

        require(
            type(view) is dict
            and type(view.get("scope")) is str
            and type(view.get("name")) is str
            and type(entries) is tuple
            and 2 <= len(entries) <= 4096,
            CHANGED,
        )
        scope = view["scope"]
        require(
            all(
                type(r) is dict and r.get("scope") == scope and r.get("choice") and r.get("superseded") is False
                for r in entries
            ),
            CHANGED,
        )
        # Rebuild the complete group, including occurrences that did not match
        # a search, while holding the membership and decision locks through save.
        with self.memory._session(scope, write=True, expected_name=view["name"]) as rows:
            groups = group_rows(_proposal_record(r) for r in rows)
            current = next((g.entries for g in groups if g.entries[0]["id"] == entries[0].get("id")), ())
            require(
                current == entries
                and all(type(v) is type(given[k]) for row, given in zip(current, entries) for k, v in row.items()),
                CHANGED,
            )
            ids = {r["id"] for r in current}
            # Retain the original encoded revisions and order of every other row.
            rows[:] = [r for r in rows if r["id"] not in ids]
        return True

    def snapshot(self, scope):
        names = self.scopes()
        require(scope in names, "Choose a listed workspace.")
        live = scope in BOARDS
        view = (
            read_board(self.home, scope)
            if live
            else dict(
                state="current", cases=[], observed=time.time(), note="Your local plan. No external accounts connected."
            )
        )
        view.update(scope=scope, name=names[scope], live=live, read_at=time.time())
        cases = view["cases"]
        notes = coverage.read(self.root / "coverage", scope) if live else {}
        view["coverage"] = notes
        # Compare the time the operator saved the note, never its due date.
        # Keep the exact original note available to review, correct or forget.
        future = {key for key, note in notes.items() if note["recorded"] > view["read_at"]}
        for c in cases:
            c["local"] = False
            note = notes.get(c["id"])
            # Keep the Hermes revision for dated evidence. Owner claims are
            # separate and apply to this exact source and ancestor set only.
            c["coverage_state"] = "none"
            if note:
                c["coverage_state"] = "stale"
                if c["id"] in future:
                    c["coverage_clock"] = True
                elif note["source"] == c["revision"] and view["state"] == "current" and c["status"] != "done":
                    c.update(owner=note["owner"], due=note["due"], coverage_state="current")
        if live and notes and view["state"] == "current":
            view["note"] = (
                "Check the clock. Coverage notes saved in the future are excluded."
                if future
                else "Hermes records with your local coverage. Changes here do not update the board."
            )
        with plan(self.root, scope, expected_name=names[scope]) as rows:
            occupied = {c["id"] for c in cases}
            require(not occupied.intersection(rows))
            parents = {_board_link(c): c["id"] for c in cases if c.get("source_key")}
            for key, r in rows.items():
                case = dict(
                    **r,
                    id=key,
                    board=scope,
                    revision=digest(r),
                    local=True,
                    reason="From your local plan.",
                    raw_status=r["status"],
                )
                if live and r["depends"] and r["depends"][0] not in rows:
                    parent = parents.get(r["depends"][0])
                    if parent:
                        case.update(depends=[parent])
                    else:
                        # Keep the plan untouched, including its saved status.
                        # A missing link cannot imply that the plan is ready.
                        case.update(
                            depends=[],
                            unverified_parent=True,
                            reason="Prerequisite unverified. Edit this commitment to choose it again.",
                        )
                        if r["status"] != "done":
                            case["status"] = "unknown"
                cases.append(case)
        if any(c.get("unverified_parent") for c in cases):
            view["note"] += " A local prerequisite needs review in Focus."
        # Never silently drop either source on overflow.
        require(
            len(cases) <= MAX_CASES and sum(len(c["depends"]) for c in cases) <= MAX_LINKS,
            "The combined plan exceeds the review limit. Choose a smaller workspace.",
        )
        identity = [scope, view["state"], [(r["id"], r["revision"]) for r in cases]]
        if notes:
            identity.append(notes)
        # A clock correction changes eligibility without changing source bytes.
        # Keep older saved scenarios valid when all note dates are current.
        if future:
            identity.append(["coverage-clock", sorted(future)])
        view["key"] = digest(identity)
        view["items"] = {c["id"]: c for c in cases}
        view["open"] = [c for c in cases if c["status"] != "done"]
        view["open"].sort(key=lambda c: (c["status"] != "blocked", c["due"] or "9999-12-31"))
        return view

    def fresh(self, view):
        current = self.snapshot(view["scope"])
        require(current["key"] == view["key"] and current["name"] == view["name"], CHANGED)
        return current

    def save(self, view, title, status="queued", owner="", due="", parent="", key=None):
        current = self.fresh(view)
        if key:
            require(current["items"].get(key, {}).get("local"), "Select a local commitment.")
        else:
            require(len(current["cases"]) < MAX_CASES)
            key = "local-" + secrets.token_hex(10)
        if due:
            try:
                require(date.fromisoformat(due).isoformat() == due)
            except (ValueError, TypeError):
                raise ValueError("Use a date such as 2027-01-20, or leave it blank.") from None
        if parent:
            require(parent in current["items"] and parent != key, "Choose a different prerequisite.")
            seen = set()
            route = [parent]
            while route:
                p = route.pop()
                require(p != key, "That would create a circular dependency.")
                if p not in seen:
                    seen.add(p)
                    route.extend(current["items"].get(p, {}).get("depends", []))
        require(sum(len(c["depends"]) for c in current["cases"] if c["id"] != key) + bool(parent) <= MAX_LINKS)
        with plan(self.root, current["scope"], edit=True, expected_name=current["name"]) as rows:
            self._check_local(current, rows)
            require(key in rows or len(rows) < 120, "This plan is full.")
            link = parent
            if parent and not current["items"][parent]["local"]:
                link = _board_link(current["items"][parent])
            rows[key] = dict(
                title=clean(title, 100),
                status=status,
                owner=owner,
                due=due,
                depends=[link] if parent else [],
                change=secrets.token_hex(12),
            )
        return key

    @staticmethod
    def _check_local(current, rows):
        require(
            {k: digest(v) for k, v in rows.items()} == {r["id"]: r["revision"] for r in current["cases"] if r["local"]},
            CHANGED,
        )

    def remove(self, view, key):
        current = self.fresh(view)
        with plan(self.root, current["scope"], edit=True, expected_name=current["name"]) as rows:
            self._check_local(current, rows)
            require(key in rows, "Only local commitments can be removed.")
            require(not any(key in r["depends"] for r in rows.values()), "Remove the dependent links first.")
            del rows[key]

    def cover(self, view, key, owner="", due=""):
        current = self.fresh(view)
        scope = current["scope"]
        item = current["items"].get(key)
        require(
            scope in BOARDS
            and current["state"] == "current"
            and item
            and not item["local"]
            and item["status"] != "done",
            "Choose an open record on a current Hermes board.",
        )
        require(
            owner in OWNERS and type(due) is str and (owner or due),
            "Set a due date or choose who covers this. Use Forget to remove a note.",
        )
        if due:
            try:
                require(date.fromisoformat(due).isoformat() == due)
            except ValueError:
                raise ValueError("Enter a date as YYYY-MM-DD.") from None
        return coverage.save(
            self.root / "coverage", scope, key, item["revision"], owner, due, expected=current["coverage"].get(key)
        )

    def uncover(self, view, key):
        # A deleted or archived source must never prevent forgetting a note.
        scope = view["scope"]
        require(scope in BOARDS and key in view["coverage"], "Choose a saved coverage note.")
        coverage.remove(self.root / "coverage", scope, key, expected=view["coverage"][key])

    def guidance(self, view, key):
        """Owner-facing references only. Keep them outside review and worker payloads."""
        from francis_guidance import index

        return index(view, key, self.memory.history(view["scope"]))

    def inspect_guidance(self, view, key, ref):
        from francis_guidance import inspect

        current = self.fresh(view)
        return inspect(current, key, self.memory.history(current["scope"]), ref)

    def review(self, view, key):
        return self._review(view, key, self.memory.history(view["scope"]))

    def _review(self, view, key, history):
        day = date.today()
        case = view["items"][key]
        require(all(r["scope"] == view["scope"] for r in history), CHANGED)
        # Historical text remains searchable. A detached source cannot
        # influence a replacement through the workspace-wide advisory count.
        observed = time.time()
        active = [r for r in history if r["principle"] and r["updated_at"] <= observed and decisions.current(view, r)]
        principles = list(dict.fromkeys(r["principle"] for r in active))
        reading = forecast(view["cases"])
        result = council.review(case, view["cases"], reading, principles)
        require(result["state"] == "current" and day == date.today(), CHANGED)
        result["principles"] = principles
        (facts, versions), basis = decision_basis(view, key, result["recommendation"], result["reason"])
        revision = digest([*facts, principles])
        if versions:
            revision = digest([revision, versions])
        binding = digest([revision, day.isoformat(), result["dissent"], view["state"]])
        if principles:
            # Two sources can carry identical guidance. Losing or replacing
            # either must refresh an open proposal even if the wording stays
            # identical. Keep origin data out of the public recommendation
            # and leave outcome-only edits independent of guidance.
            origins = sorted((r["case_id"], r["id"], r["principle"]) for r in active)
            binding = digest(["guidance-origins-v1", binding, origins])
        prior_binding = binding
        binding = decisions.bind(case, binding)
        # A completed choice is historical. Saving its own lesson must not
        # immediately make an unchanged item look undecided. Open proposals
        # are stricter: only the same day, dissent and guidance can be used.
        same = [r for r in history if r["case_id"] == key]
        request = case.get("request")

        def same_request(r):
            return bool(
                request
                and r.get("request")
                and (r["request"] == request or r["request"] in case.get("request_aliases", ()))
            )

        # A clock correction must not allow a postdated proposal or an
        # accidental duplicate. A genuinely different task stays independent.
        hold = any(
            not r["superseded"]
            and (r["decided_at"] or r["created_at"]) > observed
            and (r.get("basis") == basis or same_request(r) or r["revision"] == revision)
            for r in same
        )

        def applies(r):
            if r["superseded"] or (r["decided_at"] or r["created_at"]) > observed:
                return False
            if not r["choice"]:
                # A future-dated block can become valid with no change to
                # the source bytes. Keep legitimate legacy p2 proposals.
                if request and r["created_at"] < case["requested_at"]:
                    return False
                if r.get("request") and r["request"] != request:
                    return False
                return r.get("binding") in (binding, prior_binding)
            if "source_key" in case and not decisions.current(view, r):
                return False
            if not covers_due(case, r, day):
                return False
            if request:
                if r["decided_at"] < case["requested_at"]:
                    return False
                if r.get("request"):
                    return same_request(r)
            return r.get("basis") == basis or r["revision"] == revision

        existing = next((r for r in same if applies(r)), None)
        if existing:
            revision = existing["revision"]
            if not existing["choice"]:
                binding = existing["binding"]
            # Keep a pending p2 proposal byte-for-byte decidable after upgrade.
            request = existing.get("request")
        elif same:
            # Renew an expired or superseded recommendation without ever
            # reusing its public revision, reviving it or deleting history.
            used = {r["revision"]: r["id"] for r in same}
            while revision in used:
                revision = digest(["fresh", revision, used[revision]])
        result.update(revision=revision, binding=binding, basis=basis)
        if hold:
            result["clock_hold"] = TIME_CONFLICT
        if request:
            result["request"] = request
        return result

    def _verify_proposal(self, view, key, tip, history):
        current = self.fresh(view)
        require(
            current["state"] != "unavailable"
            and key in current["items"]
            and current["items"][key]["status"] != "done"
            and date.fromtimestamp(view["read_at"]) == date.today(),
            CHANGED,
        )
        checked = self._review(current, key, history)
        require(not checked.get("clock_hold"), TIME_CONFLICT)
        require(_stamp(checked) == _stamp(tip), CHANGED)

    def begin(self, view, key, *, expected=None):
        current = self.fresh(view)
        require(
            current["state"] != "unavailable" and key in current["items"] and current["items"][key]["status"] != "done",
            CHANGED,
        )
        history = self.memory.history(current["scope"])
        tip = self._review(current, key, history)
        require(not tip.get("clock_hold"), TIME_CONFLICT)
        if expected is None:
            expected = self._review(view, key, history)
        require(_stamp(tip) == _stamp(expected), CHANGED)
        require(date.fromtimestamp(view["read_at"]) == date.today(), CHANGED)
        decided = next(
            (r for r in history if r["case_id"] == key and r["choice"] and r["revision"] == tip["revision"]), None
        )
        if decided:
            return decided

        def verify(rows):
            self._verify_proposal(view, key, tip, rows)

        return self.memory.begin(
            current["scope"],
            key,
            _stamp(tip),
            current["items"][key]["title"],
            tip["recommendation"],
            tip["reason"],
            verify,
        )

    def decide(self, view, entry, choice, reason="", principle=""):
        current = self.fresh(view)
        key = entry["case_id"]
        require(entry["created_at"] <= time.time(), TIME_CONFLICT)
        require(
            current["scope"] == entry["scope"] and current["state"] != "unavailable" and key in current["items"],
            CHANGED,
        )
        tip = self.review(current, key)
        require(not tip.get("clock_hold"), TIME_CONFLICT)
        require(
            not entry["choice"]
            and not entry["superseded"]
            and all(entry.get(k) == tip[k] for k in ("revision", "binding", "basis")),
            CHANGED,
        )

        def verify(rows):
            require(entry in rows, CHANGED)
            self._verify_proposal(view, key, tip, rows)

        return self.memory.decide(
            current["scope"],
            entry["id"],
            _stamp(tip),
            choice,
            reason,
            principle,
            expected_version=entry["version"],
            verify=verify,
        )


def _backup_paths(cases, backups, completed):
    """Reach every open descendant, even if another branch explains the verdict.

    Traversal ends at an actual or simulated completion. Each affected target
    appears once per source, even in diamonds or cyclic evidence. This is a
    relationship, never evidence that a backup unblocked a dependent.
    """
    upstream = {}
    if not backups:
        return upstream
    active = {c["id"] for c in cases if c["status"] != "done" and c["id"] not in completed}
    children = {k: [] for k in active}
    for c in cases:
        if c["id"] in active:
            for parent in c["depends"]:
                if parent in active:
                    children[parent].append(c["id"])
    for source in sorted(backups):
        seen = {source}
        stack = [source]
        while stack:
            for child in children[stack.pop()]:
                if child not in seen:
                    seen.add(child)
                    stack.append(child)
                    upstream.setdefault(child, []).append(source)
    return upstream


def rehearse(view, days=30, away=True, completed=(), today=None, *, covering=()):
    """Try a temporary backup or completion against one immutable reading.

    A backup changes the owner input to the projection only. It cannot clear
    a blocker, mark a prerequisite done, or populate a coverage note.
    """
    common = dict(days=days, today=today or date.today())
    normal = forecast(view["cases"], absent=False, **common)
    away_only = forecast(view["cases"], absent=away, **common)
    require(
        type(covering) in (tuple, list, set, frozenset)
        and len(covering) <= MAX_CASES
        and all(type(key) is str for key in covering),
        CHANGED,
    )
    trial = set(covering)
    cases = view["cases"]
    if trial:
        candidates = {c["id"] for c in cases if c["status"] != "done" and c["owner"] in ("", "self")}
        require(
            view.get("state") == "current"
            and all(c["board"] == view["scope"] for c in cases)
            and trial <= candidates
            and len(trial) == len(covering)
            and type(completed) in (tuple, list, set, frozenset)
            and len(completed) <= MAX_CASES
            and all(type(k) is str and k not in trial for k in completed),
            CHANGED,
        )
        cases = [dict(c, owner="delegate") if c["id"] in trial else c for c in cases]
    scenario = forecast(cases, absent=away, restored=completed, **common)
    upstream = _backup_paths(cases, trial, set(completed))
    base_state = {r["id"]: r["state"] for r in normal}
    away_state = {r["id"]: r["state"] for r in away_only}
    sim_state = {r["id"]: r["state"] for r in scenario}
    for now, absent, row in zip(normal, away_only, scenario):
        row["now"] = now["state"]
        row["without_assumptions"] = absent["state"]
        row["coverage_assumed"] = row["id"] in trial
        row["upstream_backups"] = tuple(upstream.get(row["id"], ()))
        row["coverage_dependency"] = bool(row["upstream_backups"])
        if row["coverage_assumed"]:
            if row["state"] == "covered":
                row["detail"] = "Backup assumed. Actual coverage and delivery are unchanged."
                if row["period"] == "unknown":
                    row["detail"] += " No due date."
            else:
                row["detail"] = "Backup assumed. " + row["detail"]
        if row["coverage_dependency"]:
            count = len(row["upstream_backups"])
            row["detail"] += (
                " A prerequisite has a simulated backup."
                if count == 1
                else f" {count} prerequisites have simulated backups."
            )
        # Restoring normal coverage can itself be the effect of a handoff.
        row["affected"] = (
            row["coverage_assumed"]
            or row["coverage_dependency"]
            or row["state"] != now["state"]
            or row["path"] != now["path"]
            or row["path"] != absent["path"]
            or any(sim_state.get(p) != base_state.get(p) or sim_state.get(p) != away_state.get(p) for p in row["path"])
        )
    return {r["id"]: r for r in scenario}
