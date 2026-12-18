"""Read ATOM's public launch notice on demand. No login, scripts, forms or link traversal."""

from html.parser import HTMLParser
from http.client import HTTPSConnection, HTTPException
import re
import ssl
from time import monotonic


_HOST = "buildwithatom.com"
_LIMIT = 512 * 1024
_TIMEOUT = 6
_BLOCKS = frozenset(
    "article aside blockquote br dd div dl dt footer h1 h2 h3 h4 h5 h6 "
    "header hr li main nav ol p section table td th tr ul".split()
)
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_HIDDEN = frozenset("head script style template noscript svg iframe object audio video".split())


class _PublicText(HTMLParser):
    """Collect visible text blocks only, keeping inline price and date spans together."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.ignore = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        style = re.sub(r"\s+", "", attributes.get("style") or "").lower()
        if (
            self.ignore
            or tag in _HIDDEN
            or "hidden" in attributes
            or (attributes.get("aria-hidden") or "").lower() == "true"
            or "display:none" in style
            or "visibility:hidden" in style
            or {"hidden", "invisible", "sr-only"}.intersection((attributes.get("class") or "").split())
        ):
            if tag not in _VOID:
                self.ignore.append(tag)
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.ignore:
            if tag == self.ignore[-1]:
                self.ignore.pop()
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.ignore:
            self.parts.append(re.sub(r"\s+", " ", data))

    def statements(self, *, keep_questions=False):
        text = "".join(self.parts).casefold().replace("‑", "-")
        boundary = r"\n+|[.!]+(?=\s|$)" if keep_questions else r"\n+|[.?!]+(?=\s|$)"
        return [" ".join(s.split()) for s in re.split(boundary, text) if s.strip()]


_CLOSED = {
    "signup": r"(?:access )?public sign[ -]?up (?:is )?(?:in preparation|closed|not (?:yet open|open yet))",
    "checkout": r"(?:purchase )?(?:paid )?checkout (?:is )?(?:closed|not (?:yet open|open yet))",
    "download": r"account-linked downloads (?:are )?(?:unavailable|not (?:yet )?available)"
    r"(?: through this website)?(?: yet)?",
}
_CONFLICT = {
    "signup": r"\bpublic sign[ -]?up (?:is )?(?:now )?(?:open|available|live|enabled)\b",
    "checkout": r"\bcheckout (?:is )?(?:now )?(?:open|available|live|enabled)\b",
    "download": r"\baccount-linked downloads (?:are )?(?:now )?(?:available|live|enabled)\b",
}


# Require an explicit present-tense notice. A missing notice cannot establish availability.
_SITE = r"(?:atom|(?:this |the |our )?(?:site|website|service|application))"
_MAINTENANCE = re.compile(
    rf"(?:(?:{_SITE} is |we are |we['’]re )?(?:temporarily |currently )?"
    r"(?:under|undergoing|performing|down for|offline for) (?:scheduled |routine |planned )?maintenance"
    r"|(?:scheduled )?maintenance (?:is )?(?:currently )?in progress"
    rf"|(?:{_SITE} is (?:currently )?in )?maintenance mode)"
)
_SERVICE_ERROR = re.compile(
    rf"(?:{_SITE} is (?:temporarily |currently )?unavailable"
    r"|(?:http (?:error )?|error )5(?:00|02|03|04)"
    r"|(?:(?:http )?500[ :-]+)?internal server error"
    r"|(?:(?:http )?502[ :-]+)?bad gateway"
    r"|(?:(?:http )?503[ :-]+)?service (?:temporarily )?unavailable"
    r"|(?:(?:http )?504[ :-]+)?gateway time[ -]?out"
    r"|application error|server error|service error)"
)


def assess(html):
    """Report narrow public claims. Neither silence nor a positive banner proves access."""
    return _observe(html)["status"]


def _observe(html):
    if not isinstance(html, str) or len(html) > _LIMIT:
        raise ValueError("Invalid public page.")
    parser = _PublicText()
    parser.feed(html)
    parser.close()
    statements = parser.statements()
    result = {}
    for key, pattern in _CLOSED.items():
        closed = any(re.fullmatch(pattern, s) for s in statements)
        conflict = any(re.search(_CONFLICT[key], s) for s in statements)
        result[key] = "closed" if closed and not conflict else "unknown"
    prices = [s for s in statements if s.startswith("launch price")]
    dates = [s for s in statements if s.startswith("targeting ")]
    price = r"launch price\s*:\s*\$30(?:\.00)?(?: usd)?(?:\s*/\s*month| per month)"
    target = r"targeting january 1, 2027(?:, with the possibility of opening earlier)?"
    result["price"] = "30" if prices and all(re.fullmatch(price, s) for s in prices) else "unknown"
    result["target"] = "2027-01-01" if dates and all(re.fullmatch(target, s) for s in dates) else "unknown"
    notices = parser.statements(keep_questions=True)
    return {
        "status": result,
        "maintenance": any(_MAINTENANCE.fullmatch(s) for s in notices),
        "error": any(_SERVICE_ERROR.fullmatch(s) for s in notices),
    }


def next_test(status):
    """Suggest evidence to seek. This helper never opens an account or attempts payment."""
    if status["signup"] == "closed":
        return "My first test would be whether a new customer can reach signup and create an account without an invitation."
    if status["checkout"] == "closed":
        return "I’d check whether a test subscription grants the expected license without a real charge."
    if status["download"] == "closed":
        return "I’d check whether an eligible test account can download the plugin and activate it on a clean device."
    return "I’d verify signup, checkout and download separately. A public page alone can’t confirm they work."


def check():
    """One explicit request, fixed host and path. Return no page contents or request metadata."""
    return observe_access()["status"]


def observe_access():
    """Read one public page. Flags report visible notices only, never verified site health."""
    deadline = monotonic() + _TIMEOUT
    # Direct HTTPS, independent of proxy settings, browser sessions and cookie jars.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    connection = HTTPSConnection(_HOST, timeout=_TIMEOUT, context=context)
    try:
        connection.request(
            "GET", "/", headers={"Accept": "text/html", "Accept-Encoding": "identity", "Connection": "close"}
        )
        with connection.getresponse() as response:
            if (
                response.status != 200
                or response.headers.get_content_type() != "text/html"
                or response.headers.get("Content-Encoding", "identity").lower() != "identity"
                or response.headers.get_content_charset("utf-8") not in ("utf-8", "utf8")
            ):
                raise ValueError("Unexpected public page.")
            size = response.headers.get("Content-Length")
            if size is not None and not 0 < int(size) <= _LIMIT:
                raise ValueError("Unexpected page size.")
            data = bytearray()
            while len(data) <= _LIMIT:
                chunk = response.read1(min(16384, _LIMIT + 1 - len(data)))
                if monotonic() >= deadline:
                    raise TimeoutError
                if not chunk:
                    break
                data.extend(chunk)
            if not data or len(data) > _LIMIT or (size is not None and len(data) != int(size)):
                raise ValueError("Incomplete or oversized page.")
            return _observe(data.decode("utf-8"))
    except (OSError, HTTPException, ValueError):
        raise RuntimeError("I couldn’t verify the public ATOM homepage.") from None
    finally:
        connection.close()
