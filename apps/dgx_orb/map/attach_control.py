"""Stage an optional Linux Orb shell with clickable activity and inspector controls in a new folder."""

import argparse
import ast
import os
from pathlib import Path
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from attach import read_source


OVERLAY = """    def _enable_activity_overlay():
        enable = getattr(renderer.module, "enable_live_overlay", None)
        if callable(enable) and callable(getattr(renderer.module, "live_activity", None)):
            enable()

    def _paint_activity_overlay(cr, w, h, frame, shift):
        paint = getattr(renderer.module, "live_activity", None)
        if not callable(paint) or field["cap_mode"] or frame.get("cap_mode"):
            return
        # A capability frame may still be displayed during a view change.
        key = frame.get("key")
        if key and len(key) > 7 and key[7]:
            return
        paint(cr, w, h, frame, shift, field["selected"])

    _enable_activity_overlay()"""


# Let the shell's normal hit region and gesture dispatch see the same controls.
# The renderer already paints this strip, so it gets no second toolbar button.
CONTROL = """    _activity_keys = {"francis-activity"} | {
        "francis-activity-lane-" + lane
        for lane in ("reply", "model", "warmup", "review", "prediction", "business")
    }

    def _activity_controls(items, buttons):
        locate = getattr(renderer.module, "activity_rect", None)
        if field["cap_mode"] or not callable(locate):
            return items
        width, height = window.get_allocated_width(), window.get_allocated_height()
        box = locate(width, height)
        if box is None:
            return items
        x, y, w, h = box
        if not (0 <= x < x + w <= width and 0 <= y < y + h <= height):
            return items
        occupied = [*items.values(), renderer.module.zoom_rect(width, height)]
        if not field["immersive"]:
            occupied.extend(buttons[key] for key in ("lens", "attention", "cap", "target"))
        if field["detail"]:
            occupied.append(renderer.module.inspector_rect(width, height))
        if not any(x < a + c and a < x + w and y < b + d and b < y + h for a, b, c, d in occupied):
            items["activity"] = box
        return items
"""

ACTION = """        if name == "activity":
            if field["cap_mode"] or not current_map_shown():
                return True
            if field["selected"] == "francis-activity" and field["detail"]:
                # Discard any pending lookup for this selection as well.
                field.update(selected=None, detail=None, trace=None, last_click=None)
                apply_click_through()
                window.queue_draw()
                return True
            matches = [n for n in shown_scene.get("nodes", ()) if n.key == "francis-activity"]
            if len(matches) == 1:
                find_on_map(matches[0])
            return True"""


# Use the existing primary-click guard inside the inspector. The close button
# has already been handled, and non-tab clicks still stop inside the panel.
TABS = """                target = getattr(renderer.module, "activity_target", None)
                if not field["cap_mode"] and field["selected"] in _activity_keys and callable(target):
                    key = target(w, h, field["detail"], e.x, e.y)
                    if (type(key) is str and key in _activity_keys and key != field["selected"]
                            and key in shown_scene.get("hit_keys", ())):
                        matches = [n for n in shown_scene.get("nodes", ()) if n.key == key]
                        if len(matches) == 1:
                            find_on_map(matches[0])"""


def integrate(text: str) -> str:
    """Patch a known host layout without executing any supplied code."""
    if any(
        token in text
        for token in (
            "activity_rect",
            "activity_target",
            "_activity_keys",
            "_activity_controls",
            "francis-activity",
            "_enable_activity_overlay",
            "_paint_activity_overlay",
            "enable_live_overlay",
            "live_activity",
        )
    ):
        raise ValueError("The host already contains activity controls or conflicting names.")
    module = ast.parse(text)
    lines = text.split("\n")

    def function(scope, name):
        matches = [node for node in scope.body if isinstance(node, ast.FunctionDef) and node.name == name]
        if len(matches) != 1:
            raise ValueError(f"Expected one host function named {name}.")
        return matches[0]

    def replace(node, anchor, replacement):
        index = node.lineno - 1
        if text.count(anchor) != 1 or lines[index] != anchor:
            raise ValueError(f"Unexpected or ambiguous host anchor {anchor.strip()!r}.")
        lines[index] = replacement

    def statement(scope, kind, anchor, replacement):
        matches = [s for s in ast.walk(scope) if isinstance(s, kind) and lines[s.lineno - 1] == anchor]
        if len(matches) != 1 or matches[0].lineno != matches[0].end_lineno:
            raise ValueError(f"Missing or ambiguous statement in {scope.name}.")
        replace(matches[0], anchor, replacement)

    host = function(module, "serve")
    function(host, "find_on_map")
    controls = function(host, "extra_controls")
    paint = function(host, "paint_extras")
    handler = function(host, "handle_extra_control")
    click = function(host, "click")
    returns = sorted((node for node in ast.walk(controls) if isinstance(node, ast.Return)), key=lambda n: n.lineno)
    inspect = [
        s for s in handler.body if isinstance(s, ast.If) and lines[s.lineno - 1] == '        if name=="inspect":'
    ]
    if len(returns) != 2 or len(inspect) != 1:
        raise ValueError("Unexpected control or inspector dispatch in host.")
    inside = '            if hasattr(renderer.module,"inspector_scroll_limit") and x<=e.x<=x+ww and y<=e.y<=y+hh:'
    regions = [
        node
        for detail in click.body
        if isinstance(detail, ast.If) and lines[detail.lineno - 1] == '        if field["detail"]:'
        for node in detail.body
        if isinstance(node, ast.If) and lines[node.lineno - 1] == inside
    ]
    if len(regions) != 1 or len(regions[0].body) != 1 or lines[regions[0].body[0].lineno - 1].strip() != "return True":
        raise ValueError("Unexpected inspector click region in host.")
    create = '    renderer = FieldReloader(ROOT / "activity_field.py")'
    statement(host, ast.Assign, create, create + "\n" + OVERLAY)
    refresh = "            full_redraw=renderer.refresh()"
    statement(
        function(host, "poll"),
        ast.Assign,
        refresh,
        refresh + "\n            if full_redraw: _enable_activity_overlay()",
    )
    draw = function(host, "draw")
    for indent, shift in ((20, "(0,0)"), (12, "drawn_shift")):
        prefix = " " * indent
        hive = prefix + f"hive.paint(cr,extra_controls(),field,frame,{shift})"
        overlay = prefix + f"_paint_activity_overlay(cr,w,h,frame,{shift})"
        statement(draw, ast.Expr, hive, overlay + "\n" + hive)
    signature = "    def extra_controls():"
    replace(controls, signature, CONTROL + "\n" + signature)
    replace(returns[0], "            return visible", "            return _activity_controls(visible, buttons)")
    replace(returns[1], "        return controls", "        return _activity_controls(controls, buttons)")
    collect = "        controls=extra_controls()"
    replace(paint.body[0], collect, collect + '\n        controls.pop("activity", None)')
    action = '        if name=="inspect":'
    replace(inspect[0], action, ACTION + "\n" + action)
    replace(regions[0], inside, inside + "\n" + TABS)
    result = "\n".join(lines)
    compile(result, "linux_orb_galaxy.py", "exec")
    return result


def stage(source: Path, destination: Path) -> None:
    """Create one source preview. Never overwrite a running or previously staged shell."""
    payload = integrate(read_source(source).decode("utf-8")).encode("utf-8")
    destination.mkdir(mode=0o700, exist_ok=False)
    folder = os.open(destination, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(folder)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("Expected a private folder owned by the current user.")
        fd = os.open("linux_orb_galaxy.py", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=folder)
        with os.fdopen(fd, "wb") as output:
            output.write(payload)
    finally:
        os.close(folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, metavar="linux_orb_galaxy.py")
    parser.add_argument("destination", type=Path, metavar="NEW_DIR")
    args = parser.parse_args()
    try:
        stage(args.source, args.destination)
    except (OSError, SyntaxError, ValueError) as exc:
        parser.error(str(exc))
    print("Staged one Map shell. No changes to the running Orb.")
