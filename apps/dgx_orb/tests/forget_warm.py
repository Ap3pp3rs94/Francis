"""Verify open-time model preparation and deletion with warm private workers."""

import os
import shutil
import sys
import time
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
source = root / "candidate"
if __name__ != "__main__" or sys.argv[1:] != ["--live"] or not __debug__:
    raise SystemExit("Run this script with --live and assertions enabled for real local inference.")
with tempfile.TemporaryDirectory() as tmp:
    app = Path(tmp) / "app"
    app.mkdir()
    for p in source.glob("*.py"):
        shutil.copyfile(p, app / p.name)
    home = Path(tmp) / "home"
    os.environ["HOME"] = str(home)
    (home / ".local/share/francis").mkdir(parents=True, mode=0o700)
    sys.path.insert(0, str(app))
    import orb_message_surface as surface
    import francis_models as models
    import francis_bolt_chat as chat
    import francis_warm as warm
    from orb_message_store import OrbMessages

    store = OrbMessages(app / "runtime")
    assert surface._HERE == app and store.file.is_relative_to(app) and models.STATE_DIR.is_relative_to(home)
    print("Opening synthetic ordinary Reply in", source)
    t = time.monotonic()
    surface._prepare_reply()
    assert warm._endpoint(os.getpid()).is_socket()
    print(f"Opening returned in {time.monotonic() - t:.3f}s, allowing seven seconds of simulated reading.")
    time.sleep(7)

    def ask(body, stale=None):
        assert not chat.permitted(body) and not chat.public_web.intent(body)
        cur = store.post_human(body)
        t = time.monotonic()
        out = surface.send_francis(cur, None, recent=stale or store.rows())
        print(f"{body} | {time.monotonic() - t:.3f}s | {models.read('last')} | {out.get('text')}")
        assert out["status"] == "complete" and not out["orb_tools_completed"]
        store.settle(cur["id"], reply=out["text"])
        return out["text"].lower()

    assert "violet" in ask("Reply with just the word violet.")
    for mode, token in [("bolt", "Quartzbadger"), ("qwen", "Moonkestrel"), ("flash", "Sandviper")]:
        ask("/model " + mode)
        assert models.read("mode") == mode
        assert token.lower() in ask(f"The badge code is {token}. Repeat only the code.")
        assert models.read("last") == mode
        stale = store.rows()
        target = store.history(query=token)
        assert target.removable and token in str(chat.context(stale))
        store.forget_exchange(target)
        assert token not in str(store.rows())
        reply = ask("What is the badge code? If it is absent, answer just UNKNOWN.", stale)
        assert token.lower() not in reply and "unknown" in reply, reply
        assert models.read("last") == mode
    print("All three warm engines respected deletion despite stale UI history. No desktop calls.")
