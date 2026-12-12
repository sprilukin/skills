import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import attach

PATH = "/api/v1/workspaces/ws/projects/proj/work-items/item/attachments/"


class Fake(BaseHTTPRequestHandler):
    log = []
    credentials = None

    def log_message(self, *args):
        pass

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length", 0)))

    def reply(self, status, payload=None):
        raw = json.dumps(payload).encode() if payload is not None else b""
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        body = self.body()
        Fake.log.append(("POST", self.path, self.headers.get("X-API-Key"), body))
        if self.path == PATH:
            return self.reply(200, Fake.credentials)
        if self.path == "/storage":
            return self.reply(204)
        self.reply(404)

    def do_PATCH(self):
        Fake.log.append(("PATCH", self.path, self.headers.get("X-API-Key"), self.body()))
        self.reply(204 if self.path == PATH + "att-1/" else 404)


class Attach(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = "http://127.0.0.1:%d" % self.server.server_port
        Fake.log = []
        Fake.credentials = {
            "upload_data": {"url": self.base + "/storage", "fields": {"key": "k/shot.png", "policy": "p"}},
            "attachment": {"id": "att-1"},
        }
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "shot.png"
        self.file.write_bytes(b"\x89PNG-bytes")

    def test_screenshot_goes_through_the_three_steps_with_the_file_last(self):
        self.assertEqual(attach.attach(self.base, "secret", "ws", "proj", "item", self.file), "att-1")
        steps = [(method, path) for method, path, _, _ in Fake.log]
        self.assertEqual(steps, [("POST", PATH), ("POST", "/storage"), ("PATCH", PATH + "att-1/")])
        asked = json.loads(Fake.log[0][3])
        self.assertEqual(asked, {"name": "shot.png", "type": "image/png", "size": 10})
        form = Fake.log[1][3]
        self.assertLess(form.index(b'name="key"'), form.index(b'name="file"'))
        self.assertTrue(form.rstrip().endswith(b"--"))
        self.assertIn(b"\x89PNG-bytes", form)
        self.assertEqual(json.loads(Fake.log[2][3]), {"is_uploaded": True})

    def test_key_goes_to_plane_and_never_to_storage(self):
        attach.attach(self.base, "secret", "ws", "proj", "item", self.file)
        self.assertEqual([key for _, _, key, _ in Fake.log], ["secret", None, "secret"])

    def test_unknown_credentials_shape_names_the_keys_it_saw(self):
        Fake.credentials = {"detail": "ok"}
        with self.assertRaises(attach.AttachError) as raised:
            attach.attach(self.base, "k", "ws", "proj", "item", self.file)
        self.assertIn("detail", str(raised.exception))
        self.assertEqual(len(Fake.log), 1)

    def test_server_refusal_is_an_error_without_the_key(self):
        with self.assertRaises(attach.AttachError) as raised:
            attach.attach(self.base, "secret", "ws", "proj", "other-item", self.file)
        self.assertIn("404", str(raised.exception))
        self.assertNotIn("secret", str(raised.exception))

    def test_missing_file_is_an_error_before_any_request(self):
        with self.assertRaises(attach.AttachError):
            attach.attach(self.base, "k", "ws", "proj", "item", self.file.with_name("none.png"))
        self.assertEqual(Fake.log, [])

    def test_main_needs_the_environment(self):
        with mock.patch.dict(os.environ, clear=True):
            self.assertEqual(attach.main(["p", "i", str(self.file)]), 2)


if __name__ == "__main__":
    unittest.main()
