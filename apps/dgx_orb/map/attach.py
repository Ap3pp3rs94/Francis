"""Stage the Map activity display in a new private folder, leaving the source renderer untouched."""

import argparse
import ast
import os
from pathlib import Path
import stat


HERE = Path(__file__).resolve().parent
LIMIT = 262144  # FieldReloader's source limit, in bytes
SUPPORT = (
    HERE.parent / "candidate" / "francis_activity.py",
    HERE.parent / "candidate" / "francis_capabilities.py",
    HERE.parent / "candidate" / "francis_growth.py",
    HERE.parent / "candidate" / "francis_practice.py",
    HERE.parent / "candidate" / "francis_skill_cases.py",
    HERE.parent / "candidate" / "francis_skill_record.py",
    HERE.parent / "candidate" / "francis_focus.py",
    HERE.parent / "candidate" / "francis_chat_state.py",
    HERE.parent / "candidate" / "francis_direction.py",
    HERE.parent / "candidate" / "francis_journal_sources.py",
    HERE.parent / "candidate" / "francis_life_clock.py",
    HERE.parent / "candidate" / "francis_life_state.py",
    HERE.parent / "candidate" / "francis_delivery.py",
    HERE / "francis_map_activity.py",
    HERE / "francis_live_panel.py",
    HERE / "francis_lanes.py",
    HERE / "francis_activity_graph.py",
    HERE / "francis_work_map.py",
    HERE / "francis_compact_hook.py",
    HERE / "francis_wake.py",
    HERE / "francis_synapses.py",
    HERE / "francis_overview.py",
    HERE / "francis_life_view.py",
    HERE / "francis_lesson_view.py",
    HERE / "francis_capability_view.py",
)

# Keep the existing focus listener and GTK window when upgrading the live capability overlay.
GROWTH_RELOAD = """if hasattr(life_map, "capview") and not hasattr(life_map, "lessons"):
    from importlib import reload as _refresh_module
    _refresh_module(life_map.state.sources)
    _refresh_module(life_map.state)
    _refresh_module(life_map.overview)
    _refresh_module(life_map.capview)
    _refresh_module(life_map)
"""
CHOICE_RELOAD = """if hasattr(life_map, "growth") and "requested" not in life_map.growth.REASONS:
    from importlib import reload as _refresh_module
    _refresh_module(life_map.growth)
    _refresh_module(life_map.lessons)
    _refresh_module(life_map)
"""

DAYTIME_RELOAD = """if hasattr(life_map, "growth") and "capability" not in life_map.growth.TITLES:
    from importlib import reload as _refresh_module
    _refresh_module(life_map.capview.calls)
    _refresh_module(life_map.capview)
    _refresh_module(life_map.growth)
    _refresh_module(life_map.lessons)
    _refresh_module(life_map)
"""

CONTINUOUS_RELOAD = """if hasattr(life_map, "growth") and (
        not hasattr(life_map.growth, "SystemReview") or not hasattr(life_map.growth.SystemReview, "gpu_percent")
        or "local.system_review" not in life_map.capview.calls.LOCAL):
    from importlib import reload as _refresh_module
    _refresh_module(life_map.capview.calls)
    _refresh_module(life_map.capview)
    _refresh_module(life_map.growth)
    _refresh_module(life_map.lessons)
    _refresh_module(life_map)
"""

GOALS_RELOAD = """if hasattr(life_map, "growth") and not hasattr(life_map.growth, "Goal"):
    from importlib import reload as _refresh_module
    _refresh_module(life_map.growth)
    _refresh_module(life_map.overview)
    _refresh_module(life_map.lessons)
    _refresh_module(life_map)
"""

COACH_RELOAD = """if hasattr(life_map, "growth") and not hasattr(life_map.growth, "coach_text"):
    from importlib import reload as _refresh_module
    _refresh_module(life_map.growth)
    _refresh_module(life_map)
"""

LIVE_STEP_RELOAD = """if hasattr(life_map, "lessons") and not hasattr(life_map.Snapshot, "step"):
    from importlib import reload as _refresh_module
    _refresh_module(life_map.work)
    _refresh_module(life_map.synapses)
    _refresh_module(life_map.overview)
    _refresh_module(life_map.lessons)
    _refresh_module(life_map)
"""

TIMING_RELOAD = """if hasattr(life_map, "capview") and "local.timing_fit" not in life_map.capview.calls.LOCAL:
    from importlib import reload as _refresh_module
    _refresh_module(life_map.capview.calls)
    _refresh_module(life_map.capview)
"""

WEIGHT_RELOAD = """if hasattr(life_map, "lessons") and not hasattr(life_map.Snapshot,"weights"):
    from importlib import reload as _refresh_module
    _refresh_module(life_map.capview.calls)
    _refresh_module(life_map.capview)
    _refresh_module(life_map.lessons)
    _refresh_module(life_map)
"""

TUNING_RELOAD = """if hasattr(life_map, "lessons") and "local.weight_store" not in life_map.capview.calls.LOCAL:
    from importlib import reload as _refresh_module
    _refresh_module(life_map.capview.calls)
    _refresh_module(life_map.capview)
    _refresh_module(life_map.lessons.records.cases)
    _refresh_module(life_map.lessons.records)
    _refresh_module(life_map.lessons)
"""


# Each anchor must be an entire, direct statement in its original scope.
HOOKS = (
    (
        None,
        "import map_signals",
        "",
        "import francis_work_map as map_activity\nimport francis_life_view as life_map\n"
        + GROWTH_RELOAD
        + CHOICE_RELOAD
        + DAYTIME_RELOAD
        + CONTINUOUS_RELOAD
        + GOALS_RELOAD
        + COACH_RELOAD
        + LIVE_STEP_RELOAD
        + TIMING_RELOAD
        + WEIGHT_RELOAD
        + TUNING_RELOAD
        + "_feed = life_map.Feed()\nactivity_rect = map_activity.activity_rect\n"
        "def activity_target(w,h,detail,x,y):\n    return map_activity.target(inspector_rect(w,h),detail,x,y)\n"
        "def enable_live_overlay():\n    _feed.enable()\n"
        "def live_activity(c,w,h,frame,shift,selected):\n    _feed.present(c,w,h,frame,shift,selected,console,Node)",
    ),
    (
        "inspector_scroll_limit",
        "    _,_,ww,hh=inspector_rect(w,h)",
        "    limit = _feed.limit(inspector_rect(w,h), detail, cairo, console)\n    if limit is not None: return limit",
        "",
    ),
    (
        "draw_inspector",
        "    x,y,ww,hh=inspector_rect(w,h)",
        "    if _feed.inspector(c, inspector_rect(w,h), detail, console): return",
        "",
    ),
    ("snapshot", "    return attach_connections(nodes,catalog,probe[1])", "    nodes.extend(_feed.nodes(Node))", ""),
    (
        "inspect",
        "    if not ref:return head,lines",
        "    if map_activity.graph.member(node) or life_map.member(node): return _feed.inspect(node.key)",
        "",
    ),
    (
        "_sphere_world",
        "    return growth.complete_tree(out,branches)",
        "    map_activity.graph.place(out,branches)\n    life_map.place(out,branches)",
        "",
    ),
    (
        "draw_labels",
        "    occupied=[]",
        "    if _feed.scene(c,w,h,ordered,xy,selected,alpha,blocked,console): return []",
        "",
    ),
    ("draw_zoom_control", "    console.zoom(c,zoom_rect(w,h),scale)", "", "    _feed.paint(c,w,h,console)"),
    (
        "draw_labels",
        "    blocked=[(cx-43,cy-44,cx+43,cy+61),\n"
        "             (0,0,w,70),(0,h-75,w,h),(0,71,min(w,749),119),(w-186,71,w,119)]",
        "",
        "    blocked.extend(_feed.blocked(w,h))",
    ),
)


def integrate(text: str) -> str:
    """Insert the display hooks into the supported renderer without importing or running it."""
    if any(key in text for key in ("map_activity", "life_map", "_feed", "AttentionFeed", "francis-life")):
        raise ValueError("Renderer already includes activity hooks or conflicting names.")
    tree = ast.parse(text)
    lines = text.split("\n")
    for scope, anchor, before, after in HOOKS:
        body = tree.body
        if scope:
            functions = [s for s in body if isinstance(s, ast.FunctionDef) and s.name == scope]
            if len(functions) != 1:
                raise ValueError(f"Expected one renderer function named {scope}.")
            body = functions[0].body
        if text.count(anchor) != 1 or not any("\n".join(lines[s.lineno - 1 : s.end_lineno]) == anchor for s in body):
            raise ValueError(f"Unexpected or ambiguous renderer code in {scope or 'imports'}.")
    for _, anchor, before, after in HOOKS:
        text = text.replace(anchor, "\n".join(part for part in (before, anchor, after) if part))
    replacements = {
        "    _signal_snapshot=(nodes,graph.signals)\n    return nodes": "    _signal_snapshot=(nodes,graph.signals)\n"
        "    _feed.observe(nodes,map_relationships(nodes))\n    return nodes",
        "    return _sphere_world(signature)": "    return life_map.overview.fixed(_sphere_world(signature))",
        "    return project_sphere(growth.emerging_world(sphere_world(nodes),growth_frame),w,h,angle,tilt,eye=eye)": "    return project_sphere(life_map.overview.emerging(growth.emerging_world,sphere_world(nodes),growth_frame),w,h,angle,tilt,eye=eye)",
    }
    for anchor, replacement in replacements.items():
        if text.count(anchor) != 1:
            raise ValueError("Unexpected projection or snapshot implementation.")
        text = text.replace(anchor, replacement)
    project = [s for s in tree.body if isinstance(s, ast.FunctionDef) and s.name == "project_sphere"]
    if len(project) != 1 or ast.get_source_segment("\n".join(lines), project[0].body[-1]) != "return out":
        raise ValueError("Unexpected map projection.")
    # Replace only the return of project_sphere, never another helper returning out.
    block = ast.get_source_segment("\n".join(lines), project[0])
    text = text.replace(block, block.removesuffix("return out") + "return life_map.overview.orbit(world,out,w,h,angle)")
    # Both GPU and Cairo enumerate this same direct loop. Preserve the
    # original parent, capability and source checks for every other node.
    membership = '        if n.parent and (n.kind.startswith(("cap-", "structure"))'
    scopes = [s for s in tree.body if isinstance(s, ast.FunctionDef) and s.name == "map_relationships"]
    if (
        len(scopes) != 1
        or text.count(membership) != 1
        or not any(
            isinstance(loop, ast.For)
            and lines[loop.lineno - 1] == "    for n in nodes:"
            and isinstance(loop.body[0], ast.If)
            and lines[loop.body[0].lineno - 1] == membership
            for loop in scopes[0].body
        )
    ):
        raise ValueError("Expected one supported map relationship loop.")
    text = text.replace(
        membership, membership.replace("(n.kind.", "(map_activity.graph.member(n) or life_map.member(n) or n.kind.")
    )
    if len(text.encode("utf-8")) > LIMIT:
        raise ValueError("Patched renderer exceeds the Map loader's size limit.")
    compile(text, "activity_field.py", "exec")
    return text


def read_source(path: Path) -> bytes:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(f"Expected a regular file for {path.name}.")
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError(f"Source too large for {path.name}.")
    compile(data, path.name, "exec")
    return data


def stage(source: Path, destination: Path) -> None:
    """Validate all inputs before creating an isolated preview."""
    renderer = integrate(read_source(source).decode("utf-8"))
    modules = {"activity_field.py": renderer.encode("utf-8")}
    modules.update((path.name, read_source(path)) for path in SUPPORT)
    destination.mkdir(mode=0o700, exist_ok=False)
    folder = os.open(destination, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(folder)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Expected a private folder owned by the current user.")
        for name, data in modules.items():
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=folder)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
    finally:
        os.close(folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, metavar="activity_field.py")
    parser.add_argument("destination", type=Path, metavar="NEW_DIR")
    args = parser.parse_args()
    try:
        stage(args.source, args.destination)
    except (OSError, ValueError, SyntaxError) as exc:
        parser.error(str(exc))
    print("Staged the map and activity modules. The running renderer is unchanged.")
