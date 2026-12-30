"""Runs the real program against a pretend Telegram."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GROUP, OWNER = -1001, 7


class EndToEnd(unittest.TestCase):
    def test_restart_with_a_backlog(self):
        queue, deleted, asked = [], [], []

        class Telegram(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                p = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                method, result, code = self.path.rsplit("/", 1)[1], True, 200
                if method == "getUpdates":
                    asked.append(p)
                    result = [u for u in queue if u["update_id"] >= p["offset"]][:100]
                    if not result:
                        time.sleep(0.05)
                elif method in ("getMe", "getChat", "getChatMember"):
                    result = {"id": 99, "username": "x", "can_delete_messages": True}
                elif method == "deleteMessage":
                    deleted.append(p["message_id"])
                elif method == "editMessageReplyMarkup":
                    code, result = 400, None
                body = json.dumps({"ok": code == 200, "result": result, "description": "message can't be edited"}).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                try:
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Telegram)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        now = int(time.time())

        def post(uid, mid, link, date):     # t.me links are never opened, so this test needs no network
            return {"update_id": uid, "message": {"message_id": mid, "date": date, "chat": {"id": GROUP}, "text": "x",
                    "entities": [{"type": "text_link", "offset": 0, "length": 1, "url": f"https://t.me/{link}"}]}}

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            env = {**os.environ, "BOT_TOKEN": "1:SECRET", "GROUP_ID": str(GROUP), "OWNER_ID": str(OWNER), "LINK_SITES": "",
                   "DB_PATH": os.path.join(folder, "k.db"), "TELEGRAM_API": f"http://127.0.0.1:{server.server_port}",
                   "PYTHONIOENCODING": "utf-8"}

            def run_until(ready):
                program = subprocess.Popen([sys.executable, "-m", "keepsake"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                end = time.time() + 15
                while time.time() < end and not ready():
                    time.sleep(0.05)
                time.sleep(0.3)
                program.kill()
                return program.communicate()[0].decode()

            queue += [post(1, 1, "one", now), post(2, 2, "two", now)]
            out = run_until(lambda: any(a["offset"] == 3 for a in asked))
            self.assertEqual(deleted, [], out)
            # While it was down: 1 was replaced, and 3 is overdue but was kept, 100+ updates later.
            queue += [post(3, 3, "three", now - 9000), post(4, 4, "one", now)]
            queue += [{"update_id": i, "message": {"message_id": i, "date": now, "chat": {"id": GROUP}, "text": "hi"}} for i in range(5, 130)]
            queue.append({"update_id": 130, "message_reaction": {"chat": {"id": GROUP}, "message_id": 3, "user": {"id": OWNER},
                          "new_reaction": [{"type": "emoji", "emoji": "🏆"}]}})
            out += run_until(lambda: bool(deleted))
            self.assertEqual(deleted, [1], out)
            self.assertNotIn("SECRET", out)
