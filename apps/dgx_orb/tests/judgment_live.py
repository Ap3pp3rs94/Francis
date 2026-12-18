"""Opt-in DGX check with fictional observations and a disposable Reply conversation."""

import os
from pathlib import Path
import shutil
import sys
import tempfile


def exercise(tmp):
    app = tmp / "app"
    app.mkdir(mode=0o700)
    for p in (Path(__file__).resolve().parents[1] / "candidate").glob("*.py"):
        shutil.copyfile(p, app / p.name)
    home = tmp / "profile"
    (home / ".local/share/francis").mkdir(mode=0o700, parents=True)
    os.environ["HOME"] = str(home)
    sys.path.insert(0, str(app))
    import francis_business as b
    import francis_judgment as j
    import francis_idle as idle
    import francis_ventures as ventures
    import orb_message_surface as surface
    from orb_message_store import OrbMessages

    assert b.ROOT.is_relative_to(home)
    store = OrbMessages(app / "runtime")

    def send(body):
        item = store.post_human(body)
        response = surface.send_francis(dict(text=body, input_id=item["input_id"]), None)
        assert response["status"] == "complete" and not response["orb_tools_completed"]
        reply = response["text"]
        print(body, reply, flush=True)
        store.settle(item["id"], reply=reply)
        return reply

    b.observe(dict(signup="closed", checkout="closed", download="closed", price="unknown", target="unknown"))
    assert "Saved draft" in ventures.add(b.folder(), {k: "An example for field " + k for k in ventures.FIELDS})
    print("Initial review", b.priority(), flush=True)
    idle._reflect()
    first = send("/judgment")
    assert j._load()["events"][-1]["kind"] == "idle" and j.prepare_idle() is None
    send("/model bolt")
    assert send("What changed your mind?") == first
    send("/model qwen")
    assert "Recorded" in send("/venture log 1 20 14")
    assert "draft #1" in send("/judgment")
    current = j._load()["serial"]
    assert "refuted" in send(f"/judgment result {current} refuted")
    assert j._load()["events"][-1]["key"] != "venture_1"
    assert "My hypothesis" in send("/challenge")
    previous = j._load()["serial"]
    assert "My hypothesis" in send("/challenge We need to build a thousand products before testing the first one.")
    assert j._load()["serial"] == previous
    assert "refuted" in send("/judgment history")
    print("Idle reflection, handoff, revision, feedback and private challenges passed.")


if __name__ == "__main__":
    if sys.argv[1:] != ["--live"] or not __debug__:
        raise SystemExit("Use --live with assertions enabled to run the on-device test.")
    with tempfile.TemporaryDirectory() as folder:
        exercise(Path(folder))
