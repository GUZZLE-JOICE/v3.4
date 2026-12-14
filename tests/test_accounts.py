from __future__ import annotations

import tempfile
import json
import hashlib
from pathlib import Path
import sqlite3
import threading
import time
import unittest
import urllib.error
import urllib.request

from http.server import ThreadingHTTPServer

from jarvis_accounts import AccountStore, SESSION_LIFETIME_SECONDS
import jarvis_remote_server


class AccountStoreTests(unittest.TestCase):
    def test_login_session_is_remembered_for_about_a_century(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "accounts.sqlite3"
            store = AccountStore(database)
            registered = store.register("remember_me", "correct-horse")
            token_hash = hashlib.sha256(registered["token"].encode("utf-8")).hexdigest()
            self.assertGreaterEqual(SESSION_LIFETIME_SECONDS, 100 * 365 * 24 * 60 * 60)
            with sqlite3.connect(database) as db:
                expires_at = db.execute(
                    "SELECT expires_at FROM sessions WHERE token_hash=?", (token_hash,)
                ).fetchone()[0]
            self.assertGreater(expires_at - int(time.time()), 99 * 365 * 24 * 60 * 60)

    def test_account_login_profile_round_trip_and_secret_free_status(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = AccountStore(Path(directory) / "accounts.sqlite3")
            registered = store.register("test_user", "correct-horse")
            self.assertTrue(registered["token"])
            user = store.user_for_token(registered["token"])
            self.assertIsNotNone(user)
            store.set_profile(int(user["id"]), {"theme": "Gamma", "font": "Rajdhani"})
            self.assertEqual(store.get_profile(int(user["id"]))["theme"], "Gamma")
            logged_in = store.login("TEST_USER", "correct-horse")
            self.assertTrue(store.user_for_token(logged_in["token"]))
            status = store.voice_status(int(user["id"]))
            self.assertFalse(status["configured"])
            self.assertNotIn("key", status)

    def test_wrong_password_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = AccountStore(Path(directory) / "accounts.sqlite3")
            store.register("another_user", "correct-horse")
            with self.assertRaises(ValueError):
                store.login("another_user", "wrong-password")

    def test_profile_http_api_registers_and_syncs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            jarvis_remote_server._ACCOUNT_STORE = AccountStore(Path(directory) / "server-accounts.sqlite3")
            server = ThreadingHTTPServer(("127.0.0.1", 0), jarvis_remote_server.RemoteHandler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            try:
                register = urllib.request.Request(
                    base + "/profile/register",
                    data=json.dumps({"username": "http_user", "password": "correct-horse"}).encode(),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(register, timeout=3) as response:
                    created = json.loads(response.read())
                token = created["token"]
                save = urllib.request.Request(
                    base + "/profile/data",
                    data=json.dumps({"data": {"theme": "Gamma", "browsing": "external"}}).encode(),
                    headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
                    method="POST",
                )
                with urllib.request.urlopen(save, timeout=3) as response:
                    self.assertTrue(json.loads(response.read())["ok"])
                load = urllib.request.Request(
                    base + "/profile/data",
                    headers={"Authorization": "Bearer " + token},
                )
                with urllib.request.urlopen(load, timeout=3) as response:
                    loaded = json.loads(response.read())
                self.assertEqual(loaded["data"]["theme"], "Gamma")
                self.assertEqual(response.headers.get("Access-Control-Allow-Methods"), "GET, POST, OPTIONS")
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)
                jarvis_remote_server._ACCOUNT_STORE = None

    def test_tunneled_strangers_need_the_share_code_to_register(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            jarvis_remote_server._ACCOUNT_STORE = AccountStore(Path(directory) / "server-accounts.sqlite3")
            original = jarvis_remote_server.config_snapshot
            jarvis_remote_server.config_snapshot = lambda: {**original(), "access_code": "share-code-1234"}
            server = ThreadingHTTPServer(("127.0.0.1", 0), jarvis_remote_server.RemoteHandler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"

            def register(username: str, headers: dict[str, str]) -> int:
                request = urllib.request.Request(
                    base + "/profile/register",
                    data=json.dumps({"username": username, "password": "correct-horse"}).encode(),
                    headers={"Content-Type": "application/json", **headers},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(request, timeout=3) as response:
                        return response.status
                except urllib.error.HTTPError as error:
                    return error.code

            try:
                tunneled = {"CF-Connecting-IP": "203.0.113.9"}
                self.assertEqual(register("stranger", tunneled), 403)
                self.assertEqual(register("stranger", {**tunneled, "X-Jarvis-Code": "wrong-code-0000"}), 403)
                self.assertEqual(register("friend", {**tunneled, "X-Jarvis-Code": "share-code-1234"}), 200)
                self.assertEqual(register("owner_here", {}), 200)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)
                jarvis_remote_server._ACCOUNT_STORE = None
                jarvis_remote_server.config_snapshot = original

    def test_rate_limit_key_ignores_spoofed_forwarding(self) -> None:
        class Fake:
            client_address = ("127.0.0.1", 1)
            headers = {"X-Forwarded-For": "1.2.3.4, 198.51.100.7"}
        self.assertEqual(jarvis_remote_server.remote_client_key(Fake()), "198.51.100.7")


if __name__ == "__main__":
    unittest.main()
