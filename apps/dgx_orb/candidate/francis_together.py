"""One optional local handoff while the Orb checks one window.

The paths share a cancellation signal, never evidence or permissions.
Start the review on an observed glide when possible. Neither preview nor
arrival can verify an assignment. Never hold up a tool call for a review.
"""

from datetime import date
import threading
import time

import francis_hive_review as hive
import francis_visit as visit


def _position(status, pid, moving=False):
    if not status or status.get("pid") != pid or status.get("galaxy_open") is not False:
        return
    glide = status.get("glide")
    if (
        not isinstance(glide, dict)
        or glide.get("version") != 1
        or glide.get("available") is not True
        or moving
        and (glide.get("state") != "tool" or glide.get("moving") is not True)
    ):
        return
    point = glide.get("center")
    if type(point) is list and len(point) == 2 and all(type(i) is int for i in point):
        return tuple(point)


def run(app, memory, pid, cancel, progress, model, view, key, read, *, follow=False):
    if not view or view.get("state") != "current" or key not in view["items"] or view["items"][key]["status"] == "done":
        raise visit.Unavailable(hive.PROBLEM["incomplete"])
    result = []
    arrived = threading.Event()
    started = False
    # Initial position is a scheduling hint only. The preview recheck may
    # finish after the renderer's first movement update on a short glide.
    before = _position(read(), pid) if not cancel.is_set() else None

    def review():
        try:
            initial = read()
            origin = _position(initial, pid)
            underway = before is not None and before != origin and _position(initial, pid, True) is not None
            until = time.monotonic() + 1.5
            # Wait on the review thread only. A short glide may already be over.
            while (
                not underway
                and origin is not None
                and time.monotonic() < until
                and not cancel.is_set()
                and not arrived.wait(0.018)
            ):
                current = _position(read(), pid, True)
                if current is not None and origin != current:
                    break
            if cancel.is_set():
                return
            fresh = model.fresh(view)
            result.append(hive.review(model, fresh, key, cancel))
        except (OSError, ValueError, RuntimeError, KeyError):
            result.append(dict(state="changed"))

    worker = threading.Thread(target=review, name="francis-parallel-review", daemon=True)

    def launch():
        nonlocal started
        if not started and not cancel.is_set():
            try:
                worker.start()
            except RuntimeError:
                return
            started = True

    try:
        report = visit.visit(
            app, memory, pid, cancel, progress, on_preview=launch, **({"follow": True} if follow else {})
        )
    except BaseException:
        cancel.set()
        raise
    finally:
        arrived.set()
        if started:
            worker.join(hive.TIME_LIMIT + 1.2)
    if worker.is_alive():
        cancel.set()
        raise visit.Unavailable(hive.PROBLEM["timeout"])
    visit.require(not cancel.is_set(), hive.PROBLEM["stopped"])
    item = result[0] if result else {}
    if item.get("state") not in ("agree", "uncertain"):
        return report, hive.PROBLEM.get(item.get("state"), hive.PROBLEM["worker"])
    if (
        item.get("authority_claim") is not False
        or item.get("scope") != view["scope"]
        or item.get("selection") != key
        or item.get("view_key") != view["key"]
        or item.get("day") != date.today().isoformat()
        or not 0 <= time.time() - item["seen"] < 60
        or hive.STOP.exists()
    ):
        return report, hive.PROBLEM["changed"]
    try:
        model.fresh(view)
    except (OSError, ValueError, RuntimeError, KeyError):
        return report, hive.PROBLEM["changed"]
    return report, item["summary"]
