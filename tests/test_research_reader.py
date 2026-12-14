"""V3.4 Brain research reader: real text only, challenge pages skipped, private hosts blocked."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import jarvis_browser as jb  # noqa: E402

ARTICLE = """<html><head><title>How Black Holes Form - Space Explained</title><script>var x=1;</script></head>
<body><nav><p>Home | About | A very long navigation paragraph that should be ignored entirely by the reader.</p></nav>
<h1>How black holes form</h1>
<p>A stellar black hole forms when a massive star, usually more than about twenty times the mass of the Sun, runs out of nuclear fuel and its core collapses under its own gravity.</p>
<p>During the collapse the outer layers can be blown away in a supernova explosion, while the core keeps shrinking until not even light can escape from inside the event horizon.</p>
<p>Supermassive black holes, found at the centers of galaxies, are millions to billions of times heavier than the Sun and probably grew by swallowing gas and merging with other black holes.</p>
<footer><p>Copyright and cookie notices that are long enough to look like a paragraph but are page chrome.</p></footer>
</body></html>"""

CHALLENGE = """<html><head><title>DuckDuckGo</title></head><body><p>Unfortunately, bots use DuckDuckGo too.
Please complete the following challenge to confirm this search was made by a human.</p>""" + "<p>" + ("filler text " * 80) + "</p></body></html>"

DDG_RESULTS = """<html><body>
<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fblack-holes&rut=abc">How black holes form</a>
<a class="result__a" href="//duckduckgo.com/y.js?ad_domain=ads.example&u3=x">Sponsored</a>
<a class="result__a" href="https://second.example.net/space">Second result</a>
<a class="result__url" href="https://ignored.example/">not a result title</a>
<a class="result__a" href="http://192.168.1.10/admin">Private address</a>
</body></html>"""


class ReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._fetch = jb._fetch_public_html

    def tearDown(self) -> None:
        jb._fetch_public_html = self._fetch

    def fake(self, pages: dict) -> None:
        def fetch(url, timeout=9.0, limit=0):
            for key, body in pages.items():
                if key in url:
                    return url, body
            raise OSError("offline")
        jb._fetch_public_html = fetch

    def test_article_text_is_kept_and_chrome_dropped(self) -> None:
        self.fake({"example.org": ARTICLE})
        page = jb.readable_page("https://example.org/black-holes")
        self.assertIsNotNone(page)
        self.assertIn("core collapses under its own gravity", page["text"])
        self.assertNotIn("navigation paragraph", page["text"])
        self.assertNotIn("cookie notices", page["text"])
        self.assertNotIn("var x", page["text"])
        self.assertEqual(page["title"], "How Black Holes Form - Space Explained")

    def test_challenge_and_thin_pages_are_rejected(self) -> None:
        self.fake({"challenge.example": CHALLENGE, "thin.example": "<p>Too short to learn anything useful from this page.</p>"})
        self.assertIsNone(jb.readable_page("https://challenge.example/"))
        self.assertIsNone(jb.readable_page("https://thin.example/"))

    def test_search_results_skip_ads_and_private_hosts(self) -> None:
        self.fake({"html.duckduckgo.com": DDG_RESULTS})
        self.assertEqual(jb.duckduckgo_result_urls("black holes"), ["https://example.org/black-holes", "https://second.example.net/space"])

    def test_research_source_uses_first_good_page_and_respects_exclude(self) -> None:
        self.fake({"html.duckduckgo.com": DDG_RESULTS, "example.org": ARTICLE, "second.example.net": ARTICLE.replace("How Black Holes Form", "Second")})
        self.assertEqual(jb.research_source("black holes")["url"], "https://example.org/black-holes")
        self.assertEqual(jb.research_source("black holes", ["https://example.org/black-holes"])["url"], "https://second.example.net/space")

    def test_private_addresses_are_blocked(self) -> None:
        for url in ("http://localhost:5015/health", "http://127.0.0.1/", "http://192.168.0.1/", "http://10.0.0.5/", "file:///c:/x", "http://[::1]/"):
            self.assertFalse(jb._public_url_ok(url), url)
        self.assertTrue(jb._public_url_ok("https://en.wikipedia.org/wiki/Black_hole"))


if __name__ == "__main__":
    unittest.main()
