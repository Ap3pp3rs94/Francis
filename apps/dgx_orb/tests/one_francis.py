"""Exercise real Reply handoffs on synthetic exchanges in a disposable app and HOME."""

import argparse
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
TURNS = (
    (
        "bolt",
        "Who are you, and what is the Orb to you? Our prototype is called Copperfin. "
        "Our next step is to test its hinge.",
        ("francis", "orb"),
    ),
    (
        "qwen",
        "Correction, we renamed Copperfin to Indigofox. Who are you, and what are the updated name and our next step?",
        ("francis", "indigofox", "hinge"),
    ),
    (
        "flash",
        "Who am I talking to, what is the Orb to you, and what did we rename Copperfin to? What is our next step?",
        ("francis", "orb", "indigofox", "hinge"),
    ),
    ("auto", "Which assistant am I talking to and what’s the prototype called now?", ("francis", "indigofox")),
)
FILLER = (
    ("How many days are in a week?", "Seven."),
    ("What is 8 plus 5?", "Thirteen."),
    ("What is the capital of Spain?", "Madrid."),
    ("Which month follows May?", "June."),
    ("How many sides does a triangle have?", "Three."),
    ("Which planet is closest to the Sun?", "Mercury."),
    ("What is 9 times 8?", "Seventy-two."),
)


def exercise(folder, source, dry_run):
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
    print("Source", source, " |  Synthetic Reply, isolated app and preferences", flush=True)
    failures = []

    def submit(text, *, control=False):
        assert not chat.permitted(text) and not chat.public_web.intent(text)
        assert bool(models.parse(text)) == control
        item = store.post_human(text)
        recent = store.rows()
        if dry_run:
            # Only exercise the local fixture. Never dispatch a command or an inference.
            store.settle(item["id"], reply="Fixture placeholder.")
            return
        print("You:", text, flush=True)
        start = time.monotonic()
        result = surface.send_francis(item, None, recent=recent)
        seconds = time.monotonic() - start
        last = models.read("last")
        print(f"Francis ({seconds:.2f}s, last model {last}): {result.get('text', '')}", flush=True)
        assert result.get("status") == "complete" and result.get("admission_id") == item["input_id"], result
        assert result.get("orb_tools_completed") == [] and "orb_visit_status" not in result, result
        store.settle(item["id"], reply=result["text"])
        return result["text"].casefold()

    for mode, prompt, required in TURNS:
        if mode == "flash":
            for question, answer in FILLER:
                store.settle(store.post_human(question)["id"], reply=answer)
            print("Inserted seven unrelated synthetic exchanges.", flush=True)
        submit("/model " + mode, control=True)
        if mode == "flash":
            # The old five-pair payload cannot supply the name or task.
            assert "indigofox" not in str(chat.context(store.rows())[-5:]).casefold()
        if not dry_run:
            assert models.read("mode") == mode
        answer = submit(prompt)
        if dry_run:
            continue
        last = models.read("last")
        if last not in models.MODEL_IDS or (mode != "auto" and last != mode):
            failures.append(f"{mode} reported {last!r}")
        missing = [term for term in required if term not in answer]
        if missing:
            failures.append(f"{mode} missing {missing}")
    assert not failures, failures
    print(
        "Dry run passed without model calls."
        if dry_run
        else "All four identity and continuity checks passed without tools.",
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="run real local model inference")
    mode.add_argument("--dry-run", action="store_true", help="validate fixtures only, no inference")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Run without Python optimization so assertions are enabled.")
    if args.dry_run:

        def offline(event, fields):
            if event.startswith(("subprocess.", "socket.")) or event in ("os.system", "os.exec", "os.posix_spawn"):
                raise AssertionError("Unexpected external activity in dry run")

        sys.addaudithook(offline)
    with TemporaryDirectory() as tmp:
        exercise(Path(tmp).resolve(), ROOT / "candidate", args.dry_run)
