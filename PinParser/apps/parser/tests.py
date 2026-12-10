import json
from types import SimpleNamespace

from django.test import SimpleTestCase
from requests import Response

from apps.parser.services.pin_parser import PinParser
from workers.pin_fetcher import PinFetcher


class PinParserTests(SimpleTestCase):
    def setUp(self):
        self.parser = PinParser()

    def test_parses_pin_from_open_graph_metadata_when_relay_is_missing(self):
        html = """
            <html>
              <head>
                <meta property="og:type" content="pinterestapp:pin">
                <meta property="og:title" content="Pin title">
                <meta property="og:description" content="Pin description">
                <meta property="og:image" content="https://i.pinimg.com/pin.jpg">
                <meta property="og:image:alt" content="Image alt text">
                <meta property="og:see_also" content="https://www.example.com/post">
              </head>
            </html>
        """

        result = self.parser.parse(
            html,
            "https://www.pinterest.com/pin/123456789/",
            "keyword",
        )

        self.assertEqual(result["pin_id"], "123456789")
        self.assertEqual(result["title"], "Pin title")
        self.assertEqual(result["description"], "Pin description")
        self.assertEqual(result["alt_text"], "Image alt text")
        self.assertEqual(result["image_url"], "https://i.pinimg.com/pin.jpg")
        self.assertEqual(result["domain"], "example.com")
        self.assertEqual(result["keyword"], "keyword")
        self.assertIsNone(result["pinner_username"])
        self.assertIsNone(result["saves"])
        self.assertIsNone(result["creation_date"])
        self.assertIsNone(result["annotation"])

    def test_relay_data_is_still_used_when_available(self):
        pin = {
            "entityId": "123456789",
            "title": "Relay title",
            "aggregatedPinData": {"aggregatedStats": {"saves": 17}},
        }
        relay = {"data": {"v3GetPinQueryv2": {"data": pin}}}
        html = (
            "__PWS_RELAY_REGISTER_COMPLETED_REQUEST__(\"pin\", "
            f"{json.dumps(relay)});"
        )

        result = self.parser.parse(
            html,
            "https://www.pinterest.com/pin/123456789/",
            "keyword",
        )

        self.assertEqual(result["title"], "Relay title")
        self.assertEqual(result["saves"], 17)

    def test_does_not_treat_non_pin_open_graph_page_as_a_pin(self):
        html = """
            <meta property="og:type" content="website">
            <meta property="og:title" content="Sign in">
        """

        self.assertIsNone(
            self.parser.parse(
                html,
                "https://www.pinterest.com/pin/123456789/",
                "keyword",
            )
        )


class PinFetcherTests(SimpleTestCase):
    def test_only_accepts_pin_pages_or_relay_payloads(self):
        fetcher = PinFetcher(
            account=SimpleNamespace(user_agent="test-agent", cookies=[], proxy=None)
        )
        response = Response()
        response.status_code = 200
        response._content = b"""
            <meta property="og:type" content="pinterestapp:pin">
            <meta property="og:title" content="Pin title">
        """

        self.assertTrue(fetcher._is_valid_response(response))

        response._content = b"<html><title>Sign in to Pinterest</title></html>"
        self.assertFalse(fetcher._is_valid_response(response))

        response._content = b"__PWS_RELAY_REGISTER_COMPLETED_REQUEST__"
        self.assertFalse(fetcher._is_valid_response(response))

    def test_session_uses_account_cookies_and_proxy(self):
        account = SimpleNamespace(
            user_agent="test-agent",
            cookies=[{
                "name": "_pinterest_sess",
                "value": "session-cookie",
                "domain": ".pinterest.com",
                "path": "/",
                "secure": True,
            }],
            proxy=SimpleNamespace(
                host="proxy.example",
                port=8080,
                username="proxy-user",
                password="p@ss",
            ),
        )

        fetcher = PinFetcher(account=account)

        cookie = next(
            cookie for cookie in fetcher.session.cookies
            if cookie.name == "_pinterest_sess"
        )
        self.assertEqual(cookie.value, "session-cookie")
        self.assertEqual(cookie.domain, ".pinterest.com")
        self.assertEqual(
            fetcher.session.proxies["https"],
            "http://proxy-user:p%40ss@proxy.example:8080",
        )
