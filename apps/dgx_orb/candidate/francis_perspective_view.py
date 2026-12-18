"""Perspective in Francis Home, using its current scope and Living Future choices."""

from datetime import date, datetime, timedelta

from francis_perspective import Perspective, STATUS
from francis_workspace import rehearse


def show(home):
    # Home imports this view too. Use the same controls and direct-input gate.
    from francis_home_view import box, btn, date_label, pack, txt

    view = home.view
    if not view["cases"]:
        home.empty()
        return
    today = datetime.fromtimestamp(view["read_at"]).date()
    if today != date.today():
        txt(home.body, "The date changed. Refresh to start a new scenario.", "warn")
        return
    end = today + timedelta(days=home.days - 1)
    rows = rehearse(view, home.days, home.away, home.assume, today, covering=home.covering)
    body = box(home.body, v=True, gap=9)
    import francis_reading as reading

    columns = reading.Columns(body)
    tools = box(columns.left)
    mode = "away" if home.away else "available"
    period = f"If {mode} for {home.days} days    ·    {today:%b %-d} – {end:%b %-d}"
    if home.assume:
        period += f"    ·    {len(home.assume)} assumed done"
    if home.covering:
        period += f"    ·    {len(home.covering)} assumed backup" + ("s" if len(home.covering) > 1 else "")
    period_label = txt(tools, period, "body", True, 47)

    def select(key):
        if home.view is not view or home.tab != "perspective":
            return
        home.selected = key
        item, row = view["items"][key], rows[key]
        title.set_text(item["title"])
        owner = {"self": "You", "delegate": "Delegate"}.get(item["owner"], "Owner unconfirmed")
        label = "Hermes + your note" if item.get("coverage_state") == "current" else "Recorded"
        actual.set_text(
            label
            + "    ·    "
            + item["status"].capitalize()
            + "    ·    "
            + owner
            + "    ·    "
            + date_label(item["due"])
        )
        state = STATUS[row["state"]][0]
        if row["coverage_assumed"]:
            state = "Backup assumed" if row["state"] == "covered" else state + "  ·  Backup assumed"
        elif row["coverage_dependency"]:
            state += "  ·  Backup on a prerequisite"
        elif row["affected"] and row["state"] == row["now"]:
            state += "  ·  Dependency path changed"
        before = len(item["depends"])
        missing = sum(p not in view["items"] for p in item["depends"])
        after = sum(key in c["depends"] for c in view["cases"])
        counts = (
            f"{before} prerequisite{'s' if before != 1 else ''}    ·    {after} dependent{'s' if after != 1 else ''}"
        )
        if missing:
            counts += f"    ·    {missing} unresolved"
        result.set_text(f"Preview    ·    {state}    /    {counts}")

    chart = pack(columns.left, Perspective(view, rows, home.selected, select))
    btn(tools, "Fit map", chart.reset_view, "minimal")
    if view["open"]:
        btn(tools, "Adjust scenario", lambda: home.visit("outlook"))
    from francis_pair_context import offer

    offer(home, tools)
    help_label = txt(
        columns.left, "Wheel to zoom    ·    Drag to pan    ·    Arrows to inspect    ·    Enter to select", "meta"
    )
    detail = home.card(parent=columns.right, hero=True)
    band = box(detail)
    title = txt(band, "", "sub", True, 40)
    btn(band, "Evidence", home.evidence)
    btn(band, "Open in Focus", lambda: home.focus_record(view, home.selected), "strong")
    actual = txt(detail, "", "body")
    result = txt(detail, "", "ice")

    def fit(space):
        columns.fit(space)
        period_label.set_text(period.replace("    ·    ", "\n") if space else period)
        period_label.set_max_width_chars(20 if space else 47)
        help_label.set_max_width_chars(22 if space else 72)
        reading.vertical(tools, bool(space))
        reading.vertical(band, bool(space))
        if space and space[3]:
            reading.place(body, chart)
            body.reorder_child(chart, 0)
            chart.set_size_request(240, space[3])
        elif space:
            reading.place(columns.right, chart)
            columns.right.reorder_child(chart, 0)
            chart.set_size_request(min(240, space[2] or space[1]), 330)
        else:
            reading.place(columns.left, chart)
            columns.left.reorder_child(chart, 1)
            chart.set_size_request(240, 275)

    reading.layout(home, fit)
    select(home.selected)
    return chart
