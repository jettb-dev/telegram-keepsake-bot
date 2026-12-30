import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from keepsake.links import Follower, links_in, same_place


class Site(BaseHTTPRequestHandler):
    HOPS = {"/a": "/b", "/b": "/page?id=1", "/loop": "/loop", "/private/1": "/login?next=/private/1", "/old/page": "/"}

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.send_response(405)
        self.end_headers()

    def do_GET(self):
        to = self.HOPS.get(self.path)
        self.send_response(302 if to else 200)
        if to:
            self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        self.end_headers()


class Following(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.at = f"http://127.0.0.1:{self.server.server_port}"

    def test_lands_on_the_final_page(self):
        follow = Follower(public_only=False)
        self.assertEqual(follow(self.at + "/a"), self.at + "/page?id=1")
        self.assertEqual(follow(self.at + "/loop"), self.at + "/loop")

    def test_login_walls_and_dead_pages_do_not_make_links_equal(self):
        follow = Follower(public_only=False)
        self.assertEqual(follow(self.at + "/private/1"), self.at + "/private/1")
        self.assertEqual(follow(self.at + "/old/page"), self.at + "/old/page")

    def test_never_contacts_this_machine_or_its_network(self):
        hits = []
        Site.do_HEAD_original = Site.do_HEAD
        Site.do_HEAD = lambda handler: (hits.append(handler.path), Site.do_HEAD_original(handler))
        self.addCleanup(lambda: setattr(Site, "do_HEAD", Site.do_HEAD_original))
        port = self.server.server_port
        for url in (self.at + "/a", f"http://localhost:{port}/a", "http://127.0.0.1/", "http://10.0.0.1/", "http://[::1]/", "ftp://a.example/"):
            self.assertIsNone(Follower().next_hop(url), url)
        self.assertEqual(hits, [])


class Reading(unittest.TestCase):
    def test_same_place(self):
        a = same_place("https://www.a.example/x/?b=2&a=1&utm_source=chat#top")
        self.assertEqual(a, same_place("http://A.example/x?a=1&b=2"))
        self.assertNotEqual(a, same_place("https://a.example/X?a=1&b=2"))

    def test_finds_bare_hidden_and_button_links(self):
        msg = {"text": "🏆🏆 a.example here", "entities": [
                   {"type": "url", "offset": 5, "length": 9}, {"type": "text_link", "offset": 15, "length": 4, "url": "https://b.example/"}],
               "reply_markup": {"inline_keyboard": [[{"text": "go", "url": "https://c.example/"}, {"text": "x", "callback_data": "x"}]]}}
        self.assertEqual(links_in(msg), ["https://a.example", "https://b.example/", "https://c.example/"])


if __name__ == "__main__":
    unittest.main()
