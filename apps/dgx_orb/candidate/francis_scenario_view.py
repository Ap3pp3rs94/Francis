"""Living Future controls. Storage is voluntary, scope-specific and never auto-applied."""

from datetime import date

from francis_workspace import CHANGED, require
import francis_scenario_store as store


def _trial(home):
    return dict(days=home.days, away=home.away, completed=set(home.assume), covering=set(home.covering))


def unsaved(home):
    """Identity of a volatile preview, for confirming just one attempted exit."""
    if not home.assume and not home.covering:
        return None
    v = home.view
    if v and v["scope"] == home.scope:
        try:
            record = store.read(home.model, home.scope, v["name"])
            if record and store.same(v, record[0], **_trial(home)):
                return None
        except (OSError, ValueError):
            pass
    return (home.scope, id(v), home.days, home.away, frozenset(home.assume), frozenset(home.covering))


def confirm_leave(home, label, proceed):
    """Hold the preview through cancellation and through a failed Quit."""
    from francis_home_view import txt

    token = unsaved(home)
    if token is None:
        proceed(None)
        return

    def fill(p, field):
        txt(p, "This preview has unsaved assumptions.", "sub", limit=44)
        txt(
            p,
            "Cancel to keep working in Living Future. Leaving will discard these changes. "
            "Any scenario already saved on this DGX stays as it was.",
            "body",
            limit=47,
        )

    def accept(_):
        require(token == unsaved(home), CHANGED)

    home.present()
    home.form("Leave this scenario?", label, fill, accept, danger=True, desktop=True, then=lambda: proceed(token))


def _describe(days, away, completed, covering):
    count = len(covering)
    parts = [f"{days} days " + ("away" if away else "available")]
    if completed:
        parts.append(f"{len(completed)} assumed done")
    if count:
        parts.append(f"{count} backup" + ("s" if count != 1 else ""))
    return "   ·   ".join(parts)


def _offer(home, opening):
    from francis_home_view import txt

    require(home.view is opening and home.tab == "outlook", CHANGED)
    choice = _trial(home)

    def fill(p, field):
        txt(p, opening["name"], "sub", limit=45)
        txt(p, _describe(**choice), "ice", limit=46)
        txt(
            p,
            "Keep the date, availability, time range and coded references to this work. "
            "Task titles and notes stay out of the saved scenario.",
            "body",
            limit=48,
        )
        txt(
            p,
            "Resume recalculates from that day. No assignment, deadline or real status changes. "
            "Forget it here or in This DGX.",
            "meta",
            limit=48,
        )

    def save(_):
        require(home.tab == "outlook" and _trial(home) == choice, CHANGED)
        store.save(home.model, opening, **choice)

    home.form("Save this scenario?", "Save on this DGX", fill, save)


def _forget(home, scope, name, record):
    from francis_home_view import txt

    data, token = record

    def fill(p, field):
        txt(p, name, "sub", limit=45)
        if data:
            txt(p, _summary(data), "ice", limit=46)
        else:
            txt(p, "The saved scenario could not be read.", "warn", limit=46)
        txt(
            p,
            "Remove this saved scenario and clear its preview if active? Your plan and any saved forecast stay intact.",
            "body",
            limit=46,
        )

    def remove(_):
        require(home.scope == scope, CHANGED)
        active = bool(data and store.same(home.view, data, **_trial(home)))
        store.forget(home.model, scope, name, token)
        if active:
            home.clear_assumptions()

    home.form("Forget this scenario?", "Forget scenario", fill, remove, desktop=True, danger=True)


def _summary(data):
    saved = date.fromisoformat(data["start"])
    return f"Saved {saved:%b %-d, %Y}    ·    " + _describe(
        data["days"], data["away"], data["completed"], data["covering"]
    )


def _restore(home, opening, token):
    require(home.view is opening and home.scope == opening["scope"] and home.tab == "outlook", CHANGED)
    trial = store.resume(home.model, opening, token)
    home.days, home.away = trial["days"], trial["away"]
    home.assume, home.covering = trial["completed"], trial["covering"]
    home.comparing = False
    home.reload()


def panel(home, *, verified=False, manage=False):
    from francis_home_view import txt, box, btn

    scope, view = home.scope, home.view
    try:
        name = view["name"] if view else home.model.scopes()[scope]
        record = store.read(home.model, scope, name)
    except (OSError, KeyError, ValueError):
        txt(home.body, "Saved scenarios unavailable. Check local storage or reopen Francis.", "warn")
        return True
    trial = bool(home.assume or home.covering)
    if not record:
        if not manage and verified and trial:
            line = box(home.body)
            txt(line, "Preview only   ·   Keep these assumptions for later?", "meta", True, 44)
            btn(line, "Save scenario", lambda: home.guard(lambda: _offer(home, view)))
        return False
    data, token = record
    band = home.card() if manage else box(home.body, True, 4)
    if manage:
        txt(band, "Living Future    /    " + name, "sub")
    line = box(band)
    text = _summary(data) if data else "Unreadable scenario"
    txt(line, text, "meta" if data else "warn", True, 40)
    if not manage and data:
        if date.fromisoformat(data["start"]) > date.today():
            txt(band, "The save date is in the future. Check the DGX clock before resuming.", "warn")
        elif not verified or not store.matches(view, data):
            txt(band, "Work changed or could not be verified. This scenario can’t be resumed.", "warn")
        elif store.same(view, data, **_trial(home)):
            txt(band, "Using saved assumptions    ·    Calculated for today", "good")
        else:

            def resume():
                confirm_leave(home, "Discard and resume", lambda _: home.guard(lambda: _restore(home, view, token)))

            btn(line, "Resume scenario", resume, "strong")
            txt(
                band,
                ("The current preview is unsaved. " if trial else "")
                + "Resume recalculates for today. The saved date stays the same.",
                "meta",
            )
    btn(line, "Forget scenario", lambda: _forget(home, scope, name, record), "minimal")
    return True


def before_preview(home, proceed):
    """Preserve the operator's unsaved assumptions across incoming Hive previews."""
    if not home.assume and not home.covering:
        proceed()
    elif hasattr(home, "start_absence"):
        confirm_leave(home, "Discard and preview", lambda _: proceed())
    else:
        home.footer.set_text("Reset the current scenario before opening this preview.")
