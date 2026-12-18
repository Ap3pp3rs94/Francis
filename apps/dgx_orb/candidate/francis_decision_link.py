"""Read-only navigation from a completed local discussion to its Shadow card."""

from francis_discussion import Ticket

STALE = "That review changed or expired. Open the card and choose Discuss again."
BUSY = "Home has another selection or preview. Finish there before reviewing this card."


def _same_home(ticket, model, home):
    if home is None:
        return
    if (
        home.model is not model
        or home.closed is not False
        or home.dialog is not None
        or home.handoff
        or home.comparing
        or getattr(home, "assume", None)
        or getattr(home, "covering", None)
        or home.scope != ticket.scope
        or home.selected != ticket.key
    ):
        raise ValueError(BUSY)
    ticket._check_view(home.view)


def resolve(ticket, model, home=None):
    """Return exactly the snapshot validated by the original ticket, never a new ticket."""
    try:
        if type(ticket) is not Ticket:
            raise ValueError(STALE)
        _same_home(ticket, model, home)
        view = ticket.checked_view(model)
        _same_home(ticket, model, home)
        return view
    except (AttributeError, KeyError, OSError, OverflowError, RuntimeError, TypeError, ValueError) as exc:
        raise ValueError(BUSY if isinstance(exc, ValueError) and exc.args == (BUSY,) else STALE) from None
