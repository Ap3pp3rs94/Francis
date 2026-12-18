"""Bounded, explicit Reply shortcuts. Page text is data, never an instruction."""

from html.parser import HTMLParser
import json
import os
import re
import subprocess
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

GOOGLE = "https://www.google.com/"
OVERVIEW = "https://linuxcnc.org/docs/stable/html/gcode/overview.html"
QUICK = "https://www.linuxcnc.org/docs/html/gcode.html"
WIKI = "https://en.wikipedia.org/w/rest.php/v1/search/page?"
_MAX = 180_000
_PREFIX = re.compile(
    r"^(?:(?:hey,? )?francis[,! ]+)?(?:please,? |go ahead and )?"
    r"(?:(?:can|could|would|will) you (?:please )?)?",
    re.I,
)
_QUERY = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ,._'()-]{0,99}")
_PRIVATE = re.compile(
    r"\b(?:password|passcode|token|secret|credential|api[ _-]?key|bearer)\b"
    r"|(?:\d[ -]?){12,19}|[A-Za-z0-9]{24,}",
    re.I,
)
_GCODE = re.compile(
    r"(?:(?:thoroughly )?(?:learn|research|study)|look up|explain|find (?:public )?(?:sources|docs) (?:for|on)) "
    r"(?:the basics of |about )?g[ -]?code"
    r"(?: (?:from (?:public|official|outside) sources|online|in depth|thoroughly))?",
    re.I,
)


def intent(body):
    if type(body) is not str or len(body) > 180 or not body.isprintable():
        return None
    text = _PREFIX.sub("", " ".join(body.split()), count=1)
    text = re.sub(r"(?:,? please)?[.!?]{0,3}$", "", text, flags=re.I)
    if re.fullmatch(r"(?:open|go to|visit|bring up) google(?:\.com)?", text, re.I):
        return "open", GOOGLE
    if _GCODE.fullmatch(text):
        return "gcode", None
    match = re.fullmatch(r"(?:google |search google for |open google and (?:find|search for|look up) )(.+)", text, re.I)
    lookup = re.fullmatch(
        r"(?:search (?:the )?web for|look up|research|read about|search wikipedia for) (.+)", text, re.I
    )
    if match or lookup:
        query = (match or lookup)[1]
        if not _QUERY.fullmatch(query) or _PRIVATE.search(query):
            return "private", None
        return ("open", GOOGLE + "search?" + urlencode({"q": query})) if match else ("reference", query)
    return None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _fetch(url, mime):
    # Only complete, validated responses from the three fixed routes are used.
    if url not in (OVERVIEW, QUICK) and not url.startswith(WIKI):
        raise ValueError("Not a public reference route")
    opener = build_opener(_NoRedirect())
    request = Request(url, headers={"User-Agent": "Francis-Orb/1.0 (personal interactive public reference)"})
    with opener.open(request, timeout=5) as response:
        if response.status != 200 or response.geturl() != url or response.headers.get_content_type() != mime:
            raise ValueError("Unexpected public response")
        data = response.read(_MAX + 1)
    if not data or len(data) > _MAX:
        raise ValueError("Public response out of bounds")
    return data.decode("utf-8", errors="strict")


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def _plain(markup):
    parser = _Text()
    parser.feed(markup)
    parser.close()
    return " ".join("".join(parser.parts).split())


def _show(url):
    from orb_desktop_env import bind_explicit_desktop
    from orb_desktop_binding import verify_desktop

    binding = bind_explicit_desktop(
        display=os.environ["DISPLAY"], bus=os.environ["DBUS_SESSION_BUS_ADDRESS"], xauthority=os.environ["XAUTHORITY"]
    )
    env = verify_desktop(binding)
    # This is one user-requested launch, not a browser read or permission
    # to interact with the owner's tabs. If dispatch is uncertain, don't retry.
    subprocess.run(
        ["/usr/bin/gio", "open", url],
        env={"HOME": os.environ["HOME"], "PATH": "/usr/bin:/bin", **env},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=True,
    )


def answer(task, stopped):
    kind, value = task
    if stopped():
        return "Francis is stopped. Nothing was sent."
    if kind == "private":
        return "I kept that text local. Web lookups require a short public query without private information."
    if kind == "open":
        try:
            _show(value)
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError):
            return "I couldn’t confirm that Google opened. Check the browser before trying again."
        return (
            "I sent Google to your desktop browser."
            if value == GOOGLE
            else "I sent the Google results to your desktop browser."
        )
    try:
        if kind == "gcode":
            overview = _plain(_fetch(OVERVIEW, "text/html"))
            if stopped():
                return "Francis stopped before finishing the lookup."
            table = _plain(_fetch(QUICK, "text/html"))
            if "RS274/NGC" not in overview or not all(
                s in table for s in ("Rapid Move", "Linear Move", "G90, G91", "G20, G21", "Select Coordinate System")
            ):
                raise ValueError("Expected G-code reference not found")
            return (
                "I checked the LinuxCNC manuals. Here’s the order I’d learn it:\n"
                "1. Read one block at a time: G words select behavior; X, Y and Z name axes.\n"
                "2. Track units (G20/G21), distance mode (G90/G91), and the active coordinate system before reading a move.\n"
                "3. Learn rapid moves (G0), feed moves (G1), then arcs (G2/G3). Practice in a simulator first.\n"
                "This is LinuxCNC’s dialect; verify controller-specific commands before running anything on hardware.\n\n"
                f"LinuxCNC overview: {OVERVIEW}\nLinuxCNC quick reference: {QUICK}"
            )
        url = WIKI + urlencode({"q": value, "limit": 3})
        pages = json.loads(_fetch(url, "application/json"))["pages"]
        if stopped():
            return "Francis stopped before finishing the lookup."
        results = []
        for page in pages[:3]:
            title, excerpt, key = page.get("title"), page.get("excerpt"), page.get("key")
            if not all(type(x) is str and x for x in (title, excerpt, key)) or len(key) > 180:
                continue
            # No returned link is followed. The fixed host and quoted key
            # build a citation only; no page can dispatch another operation.
            if "/" in key or key in (".", "..") or not key.isprintable():
                continue
            results.append(
                f"{_plain(title)[:100]}: {_plain(excerpt)[:330]}\nhttps://en.wikipedia.org/wiki/{quote(key, safe='')}"
            )
        return (
            "I found these public reference entries on Wikipedia:\n\n" + "\n\n".join(results)
            if results
            else "Wikipedia didn’t return a matching reference for that query."
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return "I couldn’t verify the public source on this turn. I’m not treating it as checked."
