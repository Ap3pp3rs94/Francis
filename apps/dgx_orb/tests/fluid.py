"""Time eight real Reply turns. Use only disposable preferences and synthetic text."""

import argparse
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
# Simulated reading time before turn, request, expected model or saved setting, expected output.
STEPS = (
    (0, "The sample on our workbench is called Aurelia. Reply with only its name.", "bolt", "Aurelia"),
    (0, "What is its name? Just one word.", "bolt", "Aurelia"),
    (7, "Analyze which letter begins Aurelia. Give only the letter.", "qwen", "A"),
    (0, "And the last one? Just the letter.", "qwen", "a"),
    (0, "What is the sample called? Just the name.", "bolt", "Aurelia"),
    (0, "/model qwen", "qwen", None),
    (0, "What is the name of the sample on our workbench? One word.", "qwen", "Aurelia"),
    (0, "/model flash", "flash", None),
    (13, "What did we call our sample? Give just its name.", "flash", "Aurelia"),
    (0, "Its name again?", "flash", "Aurelia"),
    (0, "/model auto", "auto", None),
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
    print("Source", source, "| Synthetic Reply with disposable preferences", flush=True)
    mode = "auto"
    failures = []
    timings = []
    for n, (delay, text, target, answer) in enumerate(STEPS, 1):
        assert not chat.permitted(text) and not chat.public_web.intent(text)
        control = answer is None
        assert models.parse(text) == (target if control else None)
        if delay and not dry_run:
            print(f"Reading pause of {delay}s excluded from timings", flush=True)
            time.sleep(delay)
        item = store.post_human(text)
        recent = store.rows()
        if dry_run:
            store.settle(item["id"], reply="Fixture placeholder.")
            continue
        print(f"{n:02} You: {text}", flush=True)
        before = models.read("last")
        start = time.monotonic()
        result = surface.send_francis(item, None, recent=recent)
        seconds = time.monotonic() - start
        last, setting = models.read("last"), models.read("mode")
        print(f"   Francis ({seconds:.3f}s, mode {setting}, last {last}): {result.get('text', '')}", flush=True)
        assert result.get("status") == "complete" and result.get("admission_id") == item["input_id"], result
        assert result.get("orb_tools_completed") == [] and "orb_visit_status" not in result, result
        store.settle(item["id"], reply=result["text"])
        if control:
            mode = target
            assert before == last, "A control changed the most recent model."
        else:
            timings.append(f"{last} {seconds:.3f}s")
            if last != target:
                failures.append(f"{n:02} expected {target}, got {last}")
            # Accept differences in case, punctuation or Markdown emphasis only.
            if re.findall(r"\w+", result["text"].casefold()) != [answer.casefold()]:
                failures.append(f"{n:02} expected only {answer!r}, got {result['text']!r}")
        assert setting == mode, (setting, mode)
    if dry_run:
        print("Dry run passed without model calls or sleeps.", flush=True)
        return
    print("Model replies only |", " | ".join(timings), flush=True)
    assert not failures, failures
    print("All eight routes and replies passed. No Orb tools used. Auto restored.", flush=True)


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
