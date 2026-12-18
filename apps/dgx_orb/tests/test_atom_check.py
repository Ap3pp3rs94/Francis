"""Offline public-page fixtures. Never contact ATOM during testing."""

from email.message import Message
from io import BytesIO
from pathlib import Path
import ssl
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_atom_check as atom


UNKNOWN = {k: "unknown" for k in ("signup", "checkout", "download", "price", "target")}
CLOSED = dict(signup="closed", checkout="closed", download="closed", price="30", target="2027-01-01")
NOTICE = """
<html><head><title>ATOM</title></head><body><main>
<h2>Launch price: <strong>$30</strong>/month.</h2>
<p>Targeting January&nbsp;1, 2027, with the possibility of opening earlier.
Checkout is <span>not</span> open yet.</p>
<p>Account sign-in and billing are being checked.
Account-linked downloads are not available through this website yet.</p>
<dl><dt>Access</dt><dd>Public signup in preparation</dd>
<dt>Purchase</dt><dd>Paid checkout not yet open</dd></dl>
</main></body></html>"""


def response(data=NOTICE.encode(), status=200, headers=None):
    body = BytesIO(data)
    body.status = status
    body.headers = Message()
    for k, v in {"Content-Type": "text/html; charset=utf-8", **(headers or {})}.items():
        body.headers[k] = v
    return body


class PublicNotice(unittest.TestCase):
    def setUp(self):
        self.https = self.enterContext(patch.object(atom, "HTTPSConnection"))
        self.client = self.https.return_value

    def test_launch_notice_only_reports_advertised_values(self):
        self.assertEqual(atom.assess(NOTICE), CLOSED)
        self.assertEqual(atom.assess("<p>Checkout is not open yet.</p>"), dict(UNKNOWN, checkout="closed"))
        self.assertEqual(atom.assess("<p>Paid checkout not yet open</p>"), dict(UNKNOWN, checkout="closed"))
        self.https.assert_not_called()

    def test_hidden_scripts_comments_and_attributes_cannot_set_status(self):
        hidden = (
            "<head><title>Paid checkout not yet open</title></head>"
            "<script>Public signup in preparation</script>"
            "<style>Launch price: $30/month.</style>"
            "<template><div>Targeting January 1, 2027.</div></template>"
            "<!-- Paid checkout not yet open -->"
            '<div aria-hidden="true"><span>Paid checkout not yet open</span></div>'
            "<p hidden>Account-linked downloads are unavailable</p>"
            '<p style="display: none;">Public signup in preparation</p>'
            '<a title="Paid checkout not yet open">See the plan</a>'
        )
        self.assertEqual(atom.assess(hidden), UNKNOWN)
        self.assertEqual(atom.assess(hidden + NOTICE), CLOSED)

    def test_new_prices_dates_positive_or_conflicting_claims_do_not_imply_readiness(self):
        changed = (
            "<p>Launch price: $300/month.</p><p>Targeting January 10, 2027.</p>"
            "<p>Public signup is open.</p><p>Paid checkout is now live.</p>"
            "<p>Account-linked downloads are available.</p>"
        )
        self.assertEqual(atom.assess(changed), UNKNOWN)
        self.assertEqual(atom.assess(NOTICE + changed), UNKNOWN)
        self.assertEqual(atom.assess(""), UNKNOWN)
        self.assertEqual(atom.assess("<p>Checkout is no longer closed.</p>"), UNKNOWN)

    def test_next_test_depends_on_observed_bottleneck(self):
        self.assertIn("signup", atom.next_test(CLOSED))
        self.assertIn("subscription", atom.next_test(dict(UNKNOWN, checkout="closed")))
        self.assertIn("activate", atom.next_test(dict(UNKNOWN, download="closed")))
        self.assertIn("separately", atom.next_test(UNKNOWN))
        self.https.assert_not_called()

    def test_one_verified_get_and_no_ambient_authentication(self):
        self.client.getresponse.return_value = response(headers={"Set-Cookie": "synthetic=ignored"})
        self.assertEqual(atom.check(), CLOSED)
        self.https.assert_called_once()
        args, kwargs = self.https.call_args
        self.assertEqual(args, ("buildwithatom.com",))
        self.assertTrue(0 < kwargs["timeout"] <= 10)
        self.assertTrue(kwargs["context"].check_hostname)
        self.assertEqual(kwargs["context"].verify_mode, ssl.CERT_REQUIRED)
        self.client.request.assert_called_once_with(
            "GET", "/", headers={"Accept": "text/html", "Accept-Encoding": "identity", "Connection": "close"}
        )
        self.client.close.assert_called_once()

    def test_redirect_and_auth_challenge_are_never_followed(self):
        for status in (301, 302, 307, 308, 401, 403, 429, 500):
            with self.subTest(status=status):
                self.https.reset_mock()
                self.client.getresponse.return_value = response(
                    status=status, headers={"Location": "https://unrelated.invalid/"}
                )
                with self.assertRaises(RuntimeError):
                    atom.check()
                self.https.assert_called_once()
                self.client.request.assert_called_once()
                self.client.close.assert_called_once()

    def test_require_bounded_intact_utf8_html(self):
        for sample in (
            response(b""),
            response(b"\xff"),
            response(b"x" * (atom._LIMIT + 1)),
            response(headers={"Content-Length": str(atom._LIMIT + 1)}),
            response(headers={"Content-Length": "5"}),
            response(headers={"Content-Encoding": "gzip"}),
            response(headers={"Content-Type": "application/json"}),
        ):
            self.client.getresponse.return_value = sample
            with self.assertRaises(RuntimeError):
                atom.check()
            self.assertTrue(sample.closed)

    def test_cumulative_timeout_and_transport_failure_return_no_page_or_details(self):
        self.client.getresponse.return_value = response()
        with patch.object(atom, "monotonic", side_effect=[0, atom._TIMEOUT + 1]):
            with self.assertRaises(RuntimeError):
                atom.check()
        self.client.request.side_effect = TimeoutError("fixture detail")
        with self.assertRaises(RuntimeError) as failure:
            atom.check()
        self.assertNotIn("fixture detail", str(failure.exception))
        self.assertEqual(self.client.close.call_count, 2)


if __name__ == "__main__":

    def offline(event, args):
        if event.startswith(("subprocess.", "socket.")):
            raise AssertionError("No network or subprocesses in public-page tests")

    sys.addaudithook(offline)
    unittest.main(verbosity=2)
