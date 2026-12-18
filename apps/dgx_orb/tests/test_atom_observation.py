"""Offline fixtures for the single public homepage observation."""

from email.message import Message
from io import BytesIO
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_atom_check as atom


class PublicObservation(unittest.TestCase):
    def setUp(self):
        self.https = self.enterContext(patch.object(atom, "HTTPSConnection"))
        self.client = self.https.return_value

    def observe(self, html, status=200):
        self.https.reset_mock()
        page = BytesIO(html.encode())
        page.status = status
        page.headers = Message()
        page.headers["Content-Type"] = "text/html"
        self.client.getresponse.return_value = page
        try:
            return atom.observe_access()
        finally:
            self.https.assert_called_once()
            self.assertEqual(self.https.call_args.args, ("buildwithatom.com",))
            self.client.request.assert_called_once_with(
                "GET", "/", headers={"Accept": "text/html", "Accept-Encoding": "identity", "Connection": "close"}
            )
            self.client.getresponse.assert_called_once()
            self.client.close.assert_called_once()
            self.assertTrue(page.closed)

    def test_one_page_returns_only_status_and_explicit_notices(self):
        html = (
            "<p>Public signup in preparation.</p><p>ATOM is currently <b>under</b> maintenance.</p>"
            "<h1>503 Service&nbsp;Unavailable</h1><p>Private fixture details omitted</p>"
        )
        result = self.observe(html)
        self.assertEqual(result, {"status": atom.assess(html), "maintenance": True, "error": True})
        self.assertEqual(result["status"]["signup"], "closed")

    def test_independent_visible_notices(self):
        for text in (
            "Under maintenance!",
            "Scheduled maintenance in progress.",
            "We’re performing scheduled maintenance. Please try again later.",
            "The site is down for maintenance.",
            "This website is temporarily offline for routine maintenance.",
        ):
            with self.subTest(text=text):
                result = self.observe(f"<p>{text}</p>")
                self.assertIs(result["maintenance"], True)
                self.assertIs(result["error"], False)
        for text in (
            "Internal Server Error",
            "Service temporarily unavailable.",
            "502 Bad Gateway",
            "HTTP Error 503",
            "504 - Gateway Timeout",
            "ATOM is currently unavailable.",
        ):
            with self.subTest(text=text):
                result = self.observe(f"<h1>{text}</h1>")
                self.assertIs(result["error"], True)
                self.assertIs(result["maintenance"], False)

    def test_hidden_and_noncontent_markers_are_ignored(self):
        html = """
        <head><title>Service unavailable</title></head>
        <!-- Under maintenance --><script>Server error</script>
        <template><p>Maintenance in progress</p></template>
        <section aria-hidden="true"><p>Service unavailable</p></section>
        <div hidden>Under maintenance</div><p style="display: none">Internal server error</p>
        <div class="hidden">Maintenance mode</div><a title="Application error">About</a>
        """
        self.assertEqual(self.observe(html), {"status": atom.assess(html), "maintenance": False, "error": False})

    def test_silence_denials_questions_and_launch_limits_do_not_indicate_an_outage(self):
        html = """
        <p>Maintenance starts tomorrow. Maintenance complete. We are not under maintenance.</p>
        <p>Under maintenance?</p><p>Service unavailable?</p><p>500</p>
        <p>How to handle a server error.</p><p>We saw a service error yesterday.</p>
        <p>Checkout is closed.</p><p>Account-linked downloads are unavailable.</p>
        <p>We'll be back soon.</p><p>All systems operational.</p>
        """
        for page in (html, "<main></main>"):
            self.assertEqual(self.observe(page), {"status": atom.assess(page), "maintenance": False, "error": False})

    def test_rejected_http_responses_are_not_evidence_from_a_page(self):
        for status in (302, 403, 500, 503):
            with self.subTest(status=status), self.assertRaises(RuntimeError):
                self.observe("<h1>Service Unavailable</h1>", status=status)


if __name__ == "__main__":

    def offline(event, args):
        if event.startswith(("subprocess.", "socket.")):
            raise AssertionError("No network or subprocesses in public-page tests")

    sys.addaudithook(offline)
    unittest.main(verbosity=2)
