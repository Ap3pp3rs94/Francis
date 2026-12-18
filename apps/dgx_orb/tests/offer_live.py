"""Exercise a private draft and simulated trades with a disposable profile."""

from pathlib import Path
import os
import sys
import tempfile
import sqlite3
import shutil
import time

root = Path(__file__).resolve().parents[1]
source = root / "candidate"
if __name__ != "__main__" or sys.argv[1:] != ["--live"] or not __debug__:
    raise SystemExit("Run this script with --live and assertions enabled for real local inference.")
with tempfile.TemporaryDirectory() as temp:
    app = Path(temp) / "app"
    app.mkdir(mode=0o700)
    for p in source.glob("*.py"):
        shutil.copyfile(p, app / p.name)
    home = Path(temp) / "home"
    (home / ".local/share/francis").mkdir(parents=True, mode=0o700)
    os.environ["HOME"] = str(home)
    sys.path.insert(0, str(app))
    import francis_business as business
    import francis_models as models
    import orb_message_surface as surface
    from orb_message_store import OrbMessages

    store = OrbMessages(app / "runtime")
    assert business.ROOT.is_relative_to(home) and not store.rows()

    def send(msg):
        item = store.post_human(msg)
        t = time.monotonic()
        answer = surface.send_francis(item, None, recent=store.rows())
        assert answer["status"] == "complete" and not answer.get("orb_tools_completed")
        store.settle(item["id"], reply=answer["text"])
        print(msg, round(time.monotonic() - t, 2), models.read("last"), answer["text"], sep="\n", flush=True)
        return answer["text"]

    ans = send(
        "/venture new An offline checklist for a fictional design studio. Propose a one-week trial with a measurable goal. No website or outreach."
    )
    assert "Saved draft #1" in ans, ans
    with sqlite3.connect((business.ROOT / "ventures.sqlite3").as_uri() + "?mode=ro", uri=True) as db:
        row = db.execute("select name,buyer,problem,offer,test,success from venture where id=1").fetchone()
        assert row and len(row) == len(business._KEYS) and all(row)
    assert "1 private draft" in send("/business")
    assert "Recorded" in send("/venture log 1 10 3")
    send("/paper new Sandbox 1000")
    send("/paper buy Sandbox SIM-RED 10 20 1")
    send("/paper mark Sandbox SIM-RED 21")
    val = send("/paper compare")
    assert "9.00" in val and "1,009.00" in val
    print("Synthetic interest and simulation data discarded.")
