"""Match X11 client geometry against accessible window frame extents.

Caller must separately verify the display, process, title, managed-client
membership and frozen AT-SPI identity. No fuzzy coordinate tolerance is used.
"""

import re


def frame_geometry_matches(client, accessible, frame_property):
    """Return true only for exact client geometry or exact declared frame.

    Tuples are screen-coordinate x, y, width, height. X11 frame extents are
    left, right, top, bottom; unreasonable or malformed values fail closed.
    """
    if (
        not isinstance(client, tuple)
        or len(client) != 4
        or not isinstance(accessible, tuple)
        or len(accessible) != 4
        or any(type(v) is not int for v in client + accessible)
        or client[2] <= 0
        or client[3] <= 0
        or accessible[2] <= 0
        or accessible[3] <= 0
    ):
        return False
    if client == accessible:
        return True
    if not isinstance(frame_property, str) or len(frame_property) > 1024:
        return False
    match = re.fullmatch(
        r"\s*_NET_FRAME_EXTENTS\(CARDINAL\)\s*=\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*", frame_property
    )
    if not match:
        return False
    left, right, top, bottom = map(int, match.groups())
    if any(v > 1024 for v in (left, right, top, bottom)):
        return False
    x, y, w, h = client
    return accessible == (x - left, y - top, w + left + right, h + top + bottom)
