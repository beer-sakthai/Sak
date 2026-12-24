"""The HTTP action must check every redirect, not only the first URL."""

import asyncio
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from agent_workflow import executor as executor_module
from agent_workflow.executor import WorkflowExecutor


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.seen.append((self.path, self.headers.get("X-Api-Key")))
        target = self.server.redirects.get(self.path)
        self.send_response(302 if target else 200)
        if target:
            self.send_header("Location", target)
        self.end_headers()
        if not target:
            self.wfile.write(b"0123456789")

    def log_message(self, *args):
        pass


class TestHttpRedirects(unittest.TestCase):
    def _server(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.seen, server.redirects = [], {}
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server, f"http://127.0.0.1:{server.server_port}"

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.executor = WorkflowExecutor(storage_dir=Path(temp_dir.name))
        self.public, self.public_url = self._server()
        self.other, self.other_url = self._server()
        self.allowed = [self.public_url]
        real = executor_module._validate_url
        # The test servers are on loopback, which the real check refuses. Let the
        # "public" ones through and leave every other URL to the real check.
        patcher = mock.patch.object(
            executor_module,
            "_validate_url",
            lambda url: url if url.startswith(tuple(self.allowed)) else real(url),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        proxies = mock.patch.dict("os.environ", {"no_proxy": "*"})
        proxies.start()
        self.addCleanup(proxies.stop)

    def _get(self, path):
        params = {"url": self.public_url + path, "headers": {"X-Api-Key": "k"}}
        return asyncio.run(self.executor._execute_action("http_get", params, "s1"))

    def test_redirect_to_a_private_address_is_refused(self):
        self.public.redirects["/start"] = self.other_url + "/internal"
        with self.assertRaisesRegex(ValueError, "SSRF Protection Blocked"):
            self._get("/start")
        self.assertEqual(self.other.seen, [])

    def test_headers_stay_on_the_same_origin(self):
        self.public.redirects["/start"] = "/end"
        self.assertEqual(self._get("/start")["body"], "0123456789")
        self.assertEqual(self.public.seen, [("/start", "k"), ("/end", "k")])

    def test_headers_are_dropped_on_another_origin(self):
        self.allowed.append(self.other_url)
        self.public.redirects["/start"] = self.other_url + "/end"
        self.assertEqual(self._get("/start")["status"], 200)
        self.assertEqual(self.other.seen, [("/end", None)])

    def test_body_size_is_capped(self):
        with mock.patch.object(executor_module, "_MAX_HTTP_BODY_BYTES", 9):
            with self.assertRaisesRegex(ValueError, "larger than 9 bytes"):
                self._get("/end")
        with mock.patch.object(executor_module, "_MAX_HTTP_BODY_BYTES", 10):
            self.assertEqual(self._get("/end")["body"], "0123456789")


if __name__ == "__main__":
    unittest.main()
