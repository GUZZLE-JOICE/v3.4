"""V3.4 bridge checks: DNS-rebinding guard, token-locked owner routes, Custom AI proxy."""

import http.client
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import jarvis_browser  # noqa: E402


class FakeOpenAI(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:  # keep test output clean
        pass

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        reply = {"choices": [{"message": {"content": "pong from " + body["model"]}}],
                 "auth": self.headers.get("Authorization", "")}
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class BridgeV34Tests(unittest.TestCase):
    def test_custom_ai_proxy_round_trip(self) -> None:
        server = serve(FakeOpenAI)
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions"
            result = jarvis_browser.proxy_custom_ai(url, "sk-test", {"model": "tiny-ai", "messages": [{"role": "user", "content": "ping"}]})
            self.assertEqual(result["status"], 200)
            self.assertEqual(result["data"]["choices"][0]["message"]["content"], "pong from tiny-ai")
            self.assertEqual(result["data"]["auth"], "Bearer sk-test")
        finally:
            server.shutdown()
            server.server_close()

    def test_custom_ai_proxy_rejects_bad_input(self) -> None:
        self.assertEqual(jarvis_browser.proxy_custom_ai("file:///etc/passwd", "", {"model": "x", "messages": []})["status"], 400)
        self.assertEqual(jarvis_browser.proxy_custom_ai("http://127.0.0.1:9/v1", "", {"messages": []})["status"], 400)
        self.assertEqual(jarvis_browser.proxy_custom_ai("http://127.0.0.1:9/v1/chat/completions", "", {"model": "x", "messages": []})["status"], 502)

    def _request(self, port: int, method: str, path: str, host: str, headers: dict | None = None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        all_headers = {"Host": host, **(headers or {})}
        body = None
        if method == "POST":
            body = "{}"
            all_headers.setdefault("Content-Type", "application/json")
        connection.request(method, path, body=body, headers=all_headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data

    def test_wrong_host_is_refused_and_owner_code_needs_token(self) -> None:
        server = serve(jarvis_browser.JarvisHandler)
        port = server.server_address[1]
        good_host = f"127.0.0.1:{jarvis_browser.PORT}"
        try:
            status, _ = self._request(port, "GET", "/health", f"evil.example:{jarvis_browser.PORT}")
            self.assertEqual(status, 421)
            status, data = self._request(port, "GET", "/health", good_host, {"Sec-Fetch-Site": "same-origin"})
            self.assertEqual(status, 200)
            token = json.loads(data)["bridge_token"]
            self.assertTrue(token)
            status, data = self._request(port, "GET", "/health", good_host, {"Sec-Fetch-Site": "cross-site"})
            self.assertEqual(json.loads(data)["bridge_token"], "")
            status, _ = self._request(port, "GET", "/owner/access-code", good_host)
            self.assertEqual(status, 403)
            status, data = self._request(port, "GET", "/owner/access-code", good_host, {"X-Jarvis-Token": token})
            self.assertEqual(status, 200)
            self.assertIn("code", json.loads(data))
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
