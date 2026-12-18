"""Check self-directed aims across Reply models using only a disposable synthetic chat."""

import argparse
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
PROBLEM = "Every time I switch windows, the Orb covers the line I’m reading. I keep losing my place."
REVISION = "Actually, I want to keep the line visible without making the Orb smaller."
PREFIX = "My aim is to "


def exercise(folder, source, dry_run, blank=False):
    app = folder / "app"
    app.mkdir(mode=0o700)
    for script in source.glob("*.py"):
        shutil.copyfile(script, app / script.name)
    home = folder / "home"
    os.environ["HOME"] = str(home)
    (home / ".local/share/francis").mkdir(mode=0o700, parents=True)
    sys.path.insert(0, str(app))
    import orb_message_surface as surface
    import francis_bolt_chat as chat
    import francis_models as models
    from orb_message_store import OrbMessages

    assert surface._HERE == chat.HERE == app and models.STATE_DIR.is_relative_to(home)
    store = OrbMessages(app / "runtime")
    assert store.file.is_relative_to(app) and not store.rows()
    assert models.read("mode") == "auto" and models.read("last") is None
    print("Source", source, "| Disposable app, preferences and synthetic conversation", flush=True)
    failures = []

    def verify(ok, message):
        if not dry_run and not ok:
            print("FAIL", message, flush=True)
            failures.append(message)

    def send(text, *, generate=False):
        assert not chat.permitted(text) and not chat.public_web.intent(text)
        mode = models.parse(text) or models.read("mode")
        before = models.read("last")
        item = store.post_human(text)
        recent = store.rows()
        if dry_run:
            store.settle(item["id"], reply="Fixture placeholder.")
            return ""
        print("You:", text, flush=True)
        start = time.monotonic()
        result = surface.send_francis(item, None, recent=recent)
        elapsed = time.monotonic() - start
        last = models.read("last")
        print(f"Francis ({elapsed:.3f}s, last model {last}): {result.get('text', '')}", flush=True)
        assert result.get("status") == "complete" and result.get("admission_id") == item["input_id"], result
        assert result.get("orb_tools_completed") == [] and "orb_visit_status" not in result, result
        answer = result["text"]
        store.settle(item["id"], reply=answer)
        assert models.read("mode") == mode, mode
        if generate:
            verify(
                last in models.MODEL_IDS and (mode == "auto" or last == mode), f"{text!r} expected {mode}, got {last}"
            )
            verify(answer.startswith(PREFIX) and answer[len(PREFIX) :].strip(), f"{text!r} did not return an aim")
        else:
            verify(last == before, f"{text!r} changed the last model on a local turn")
        return answer

    if blank:
        print("No task, history, user goal or workspace assigned.", flush=True)
        initial = send("What are you trying to accomplish?", generate=True)
        verify(initial == send("/goal"), "Blank-start aim not retained")
        send("/goal done")
        verify(PREFIX not in send("/goal"), "Finished aim was still active")
        assert not failures, failures
        print("Empty-start goal formation and closure passed without tools.", flush=True)
        return
    send("/model auto")
    initial = send(PROBLEM, generate=True)
    verify(
        re.search(r"\b(?:orb|read\w*|line|place|text|window\w*)\b", initial, re.I),
        "Initial aim did not refer to the reading problem",
    )
    send("/model qwen")
    verify(send("What are you trying to accomplish?") == initial, "First recall differed")
    revised = send(REVISION, generate=True)
    verify(revised != initial, "The revised aim was unchanged")
    for i in range(1, 17):
        question = f"What is {i} plus 30?"
        store.settle(store.post_human(question)["id"], reply=f"{i + 30}.")
    assert REVISION not in [row["body"] for row in store.rows()]
    print("Inserted 16 unrelated exchanges. The revision is outside the visible history.", flush=True)
    send("/model flash")
    verify(send("/goal") == revised, "Older revision did not survive the model switch")
    fresh = send("/goal new", generate=True)
    verify(fresh != revised, "Flash repeated the previous aim verbatim")
    send("/model bolt")
    rethink = send("/goal rethink", generate=True)
    verify(rethink != fresh, "Bolt repeated the previous aim verbatim")
    send("/goal clear")
    verify(PREFIX.casefold() not in send("/goal").casefold(), "An aim remained after clearing")
    assert not failures, failures
    print(
        "Dry run passed without inference."
        if dry_run
        else "Aim creation, revision, recall, new, rethink and clear passed without Orb tools.",
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blank", action="store_true")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="run real local model inference")
    mode.add_argument("--dry-run", action="store_true", help="validate the fixtures without inference")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Run without optimization so assertions are enabled.")
    if args.dry_run:

        def offline(event, fields):
            if event.startswith(("subprocess.", "socket.")) or event in ("os.system", "os.exec", "os.posix_spawn"):
                raise AssertionError("Unexpected external activity in dry run")

        sys.addaudithook(offline)
    with TemporaryDirectory() as tmp:
        exercise(Path(tmp).resolve(), ROOT / "candidate", args.dry_run, args.blank)
