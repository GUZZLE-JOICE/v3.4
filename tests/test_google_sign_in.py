"""V3.4 Sign in with Google: account store, server checks and the local loopback flow."""

import base64
import hashlib
import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import jarvis_browser  # noqa: E402
import jarvis_remote_server  # noqa: E402
from jarvis_accounts import AccountStore  # noqa: E402

CLIENT_ID = "1234567890-test.apps.googleusercontent.com"


def fake_id_token(**claims) -> str:
    def part(value: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")
    body = {"iss": "https://accounts.google.com", "aud": CLIENT_ID, "sub": "1111", "email": "pal@gmail.com",
            "email_verified": True, "exp": time.time() + 600, **claims}
    return part({"alg": "RS256"}) + "." + part(body) + ".sig"


class AccountStoreGoogleTests(unittest.TestCase):
    def test_google_login_creates_once_then_reuses(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = AccountStore(Path(directory) / "a.sqlite3")
            with self.assertRaises(PermissionError):
                store.google_login("42", "pal@gmail.com", allow_create=False)
            first = store.google_login("42", "pal@gmail.com", allow_create=True)
            self.assertTrue(first["created"])
            self.assertEqual(first["username"], "pal")
            again = store.google_login("42", "pal@gmail.com", allow_create=False)
            self.assertFalse(again["created"])
            self.assertEqual(again["username"], "pal")
            other = store.google_login("43", "pal@outlook.com", allow_create=True)
            self.assertEqual(other["username"], "pal2")

    def test_linking_and_conflicts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = AccountStore(Path(directory) / "a.sqlite3")
            owner = store.register("oguz_test", "correct-horse")
            user = store.user_for_token(owner["token"])
            store.link_google(int(user["id"]), "77", "me@gmail.com")
            self.assertEqual(store.google_email(int(user["id"])), "me@gmail.com")
            self.assertEqual(store.google_login("77", allow_create=False)["username"], "oguz_test")
            friend = store.user_for_token(store.register("friend_x", "correct-horse")["token"])
            with self.assertRaises(ValueError):
                store.link_google(int(friend["id"]), "77")


class ServerClaimTests(unittest.TestCase):
    def test_claims_are_checked(self) -> None:
        self.assertEqual(jarvis_remote_server.verify_google_claims(fake_id_token(), CLIENT_ID)["sub"], "1111")
        for bad in ({"aud": "someone-else.apps.googleusercontent.com"}, {"iss": "https://evil.example"},
                    {"exp": time.time() - 3600}, {"email_verified": False}, {"sub": ""}):
            with self.assertRaises(ValueError, msg=str(bad)):
                jarvis_remote_server.verify_google_claims(fake_id_token(**bad), CLIENT_ID)
        with self.assertRaises(ValueError):
            jarvis_remote_server.verify_google_claims("not-a-token", CLIENT_ID)

    def test_exchange_refuses_odd_redirects(self) -> None:
        settings = {"google_client_id": CLIENT_ID, "google_client_secret": "s"}
        with self.assertRaises(ValueError):
            jarvis_remote_server.google_exchange_code(settings, "code", "v" * 64, "https://evil.example/auth/google/callback")
        with self.assertRaises(ValueError):
            jarvis_remote_server.google_exchange_code({}, "code", "v" * 64, "http://127.0.0.1:5015/auth/google/callback")


class ServerHttpGoogleTests(unittest.TestCase):
    def test_new_google_users_on_a_tunnel_need_the_share_code(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            jarvis_remote_server._ACCOUNT_STORE = AccountStore(Path(directory) / "s.sqlite3")
            original_config, original_exchange = jarvis_remote_server.config_snapshot, jarvis_remote_server.google_exchange_code
            jarvis_remote_server.config_snapshot = lambda: {**original_config(), "access_code": "share-code-1234", "google_client_id": CLIENT_ID, "google_client_secret": "sec"}
            jarvis_remote_server.google_exchange_code = lambda settings, code, verifier, redirect: jarvis_remote_server.verify_google_claims(fake_id_token(sub=code), CLIENT_ID)
            server = ThreadingHTTPServer(("127.0.0.1", 0), jarvis_remote_server.RemoteHandler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{server.server_address[1]}"

            def google(code: str, headers: dict) -> tuple[int, dict]:
                request = urllib.request.Request(base + "/profile/google", method="POST",
                                                 data=json.dumps({"code": code, "code_verifier": "v" * 64, "redirect_uri": "http://127.0.0.1:5015/auth/google/callback"}).encode(),
                                                 headers={"Content-Type": "application/json", **headers})
                try:
                    with urllib.request.urlopen(request, timeout=3) as response:
                        return response.status, json.loads(response.read())
                except urllib.error.HTTPError as error:
                    return error.code, json.loads(error.read())

            try:
                with urllib.request.urlopen(base + "/profile/google/config", timeout=3) as response:
                    config = json.loads(response.read())
                self.assertTrue(config["enabled"])
                self.assertNotIn("client_secret", json.dumps(config))
                tunneled = {"CF-Connecting-IP": "203.0.113.5"}
                self.assertEqual(google("9001", tunneled)[0], 403)
                status, body = google("9001", {**tunneled, "X-Jarvis-Code": "share-code-1234"})
                self.assertEqual(status, 200)
                self.assertTrue(body["created"])
                status, body = google("9001", tunneled)  # existing Google account: no code needed
                self.assertEqual(status, 200)
                self.assertFalse(body["created"])
                self.assertEqual(google("9002", {})[0], 200)  # owner's own PC
            finally:
                server.shutdown()
                server.server_close()
                jarvis_remote_server.config_snapshot = original_config
                jarvis_remote_server.google_exchange_code = original_exchange
                jarvis_remote_server._ACCOUNT_STORE = None


class LocalLoopbackFlowTests(unittest.TestCase):
    def test_start_callback_poll_with_pkce(self) -> None:
        opened = []
        original = jarvis_browser.open_in_system_browser
        jarvis_browser.open_in_system_browser = opened.append
        server = ThreadingHTTPServer(("127.0.0.1", 0), jarvis_browser.JarvisHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with self.assertRaises(ValueError):
                jarvis_browser.start_google_sign_in("not-a-client-id")
            flow = jarvis_browser.start_google_sign_in(CLIENT_ID)
            query = urllib.parse.parse_qs(urllib.parse.urlparse(opened[0]).query)
            self.assertEqual(query["redirect_uri"][0], f"http://127.0.0.1:{jarvis_browser.PORT}/auth/google/callback")
            self.assertEqual(query["scope"][0], "openid email profile")
            self.assertEqual(jarvis_browser.poll_google_sign_in(flow["state"])["status"], "pending")
            connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
            connection.request("GET", "/auth/google/callback?" + urllib.parse.urlencode({"state": flow["state"], "code": "4/abc"}),
                               headers={"Host": f"127.0.0.1:{jarvis_browser.PORT}"})
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn(b"SIGNED IN", response.read())
            ready = jarvis_browser.poll_google_sign_in(flow["state"])
            self.assertEqual(ready["status"], "ready")
            self.assertEqual(ready["code"], "4/abc")
            challenge = base64.urlsafe_b64encode(hashlib.sha256(ready["code_verifier"].encode()).digest()).decode().rstrip("=")
            self.assertEqual(challenge, query["code_challenge"][0])
            self.assertEqual(jarvis_browser.poll_google_sign_in(flow["state"])["status"], "expired")  # one use only
            ok, _ = jarvis_browser.finish_google_redirect({"state": "unknown", "code": "x"})
            self.assertFalse(ok)
        finally:
            jarvis_browser.open_in_system_browser = original
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
