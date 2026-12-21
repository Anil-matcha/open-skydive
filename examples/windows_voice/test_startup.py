"""Offline tests for opt-in behavior, language and transport boundaries."""

import io
import unittest
from contextlib import redirect_stderr

import httpx

from phrases import display
from startup import live_requested
from urdu import Cloudflare, selftest


class StartupTests(unittest.TestCase):
    def test_default_offline(self):
        self.assertFalse(live_requested([]))

    def test_explicit_opt_in(self):
        self.assertTrue(live_requested(["--live", "--cloudflare"]))

    def test_partial_or_abbreviated_opt_in_rejected(self):
        for args in (["--live"], ["--cloudflare"], ["--li", "--cloudflare"]):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                live_requested(args)

    def test_bilingual_preview(self):
        roman, urdu = display("کروم کھولو")
        self.assertIn("kholo", roman.lower())
        self.assertIn("کھولو", urdu)

    def test_urdu_wav(self):
        selftest()

    def test_invalid_account(self):
        with self.assertRaises(ValueError):
            Cloudflare("../unexpected", lambda: "mock")


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_redirect_blocked(self):
        destinations = []

        def redirect(request):
            destinations.append(request.url.host)
            return httpx.Response(307, headers={"Location": "https://example.invalid/"})

        engine = Cloudflare("0" * 32, lambda: "mock", httpx.MockTransport(redirect))
        try:
            with self.assertRaisesRegex(RuntimeError, "HTTP 307"):
                await engine.transcribe(bytes(320), 16000)
            self.assertEqual(destinations, ["api.cloudflare.com"])
        finally:
            await engine.client.aclose()

    async def test_transport_errors_hide_request_details(self):
        def fail(request):
            raise httpx.ConnectError("sensitive request details", request=request)

        engine = Cloudflare("0" * 32, lambda: "mock", httpx.MockTransport(fail))
        try:
            with self.assertRaisesRegex(RuntimeError, "^Cloudflare connection failed$"):
                await engine.transcribe(bytes(320), 16000)
        finally:
            await engine.client.aclose()
