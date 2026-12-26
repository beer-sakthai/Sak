"""The HTTP action must check every redirect, not only the first URL."""

import asyncio
import os
import socket
import ssl
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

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
        self.real_validate_url = executor_module._validate_url

        def allow_local_test_url(url):
            if not url.startswith(tuple(self.allowed)):
                return self.real_validate_url(url)
            clean_url = url.split("#", 1)[0]
            parsed = urlsplit(clean_url)
            port = parsed.port or 80
            request_target = parsed.path or "/"
            if parsed.query:
                request_target += f"?{parsed.query}"
            # These test-only targets intentionally point to loopback so the
            # integration tests can use local HTTP servers.
            addresses = (
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    socket.IPPROTO_TCP,
                    (parsed.hostname, port),
                ),
            )
            return executor_module._ValidatedURL(
                url=clean_url,
                scheme=parsed.scheme,
                hostname=parsed.hostname,
                port=port,
                request_target=request_target,
                addresses=addresses,
            )

        # The test servers are on loopback, which the real check refuses. Let the
        # "public" ones through and leave every other URL to the real check.
        patcher = mock.patch.object(
            executor_module,
            "_validate_url",
            allow_local_test_url,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        proxies = mock.patch.dict("os.environ", {"no_proxy": "*", "NO_PROXY": "*"})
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

    def test_dns_rebinding_cannot_change_the_dialed_address(self):
        port = self.public.server_port
        url = f"http://rebinding.test:{port}/end"
        public_answer = [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", port))
        ]
        private_answer = [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", port))
        ]
        dialed_addresses = []

        def route_test_socket_to_local_server(family, socktype, proto, sockaddr, timeout):
            dialed_addresses.append(sockaddr)
            return socket.create_connection(("127.0.0.1", port), timeout=timeout)

        with (
            mock.patch.object(
                executor_module,
                "_resolve_host",
                side_effect=[public_answer, private_answer],
            ) as resolver,
            mock.patch.object(
                executor_module,
                "_connect_pinned_socket",
                side_effect=route_test_socket_to_local_server,
            ),
        ):
            result = asyncio.run(
                self.executor._execute_action(
                    "http_get",
                    {"url": url, "headers": {"X-Api-Key": "k"}},
                    "s1",
                )
            )

        self.assertEqual(result["status"], 200)
        self.assertEqual(resolver.call_count, 1)
        self.assertEqual(dialed_addresses, [("8.8.8.8", port)])
        self.assertEqual(self.public.seen, [("/end", "k")])

    def test_pinned_socket_connects_to_the_supplied_sockaddr(self):
        sockaddr = ("8.8.8.8", 443)
        fake_socket = mock.Mock()
        with mock.patch.object(
            executor_module.socket, "socket", return_value=fake_socket
        ) as factory:
            result = executor_module._connect_pinned_socket(
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                sockaddr,
                3.0,
            )

        self.assertIs(result, fake_socket)
        factory.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
        fake_socket.settimeout.assert_called_once_with(3.0)
        fake_socket.connect.assert_called_once_with(sockaddr)

    def test_caller_cannot_override_host_header(self):
        with self.assertRaisesRegex(ValueError, "controlled by the outbound client"):
            asyncio.run(
                self.executor._execute_action(
                    "http_get",
                    {"url": self.public_url + "/end", "headers": {"Host": "127.0.0.1"}},
                    "s1",
                )
            )

    def test_configured_proxy_is_not_silently_bypassed(self):
        proxy_environment = {
            "http_proxy": "http://proxy.example:3128",
            "HTTP_PROXY": "http://proxy.example:3128",
            "no_proxy": "",
            "NO_PROXY": "",
        }
        with (
            mock.patch.dict(os.environ, proxy_environment),
            self.assertRaisesRegex(ValueError, "proxy is configured"),
        ):
            self._get("/end")

    def test_pinned_https_connection_enforces_tls_v1_2_minimum(self):
        target = executor_module._ValidatedURL(
            url="https://example.com/",
            scheme="https",
            hostname="example.com",
            port=443,
            request_target="/",
            addresses=(
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    socket.IPPROTO_TCP,
                    ("93.184.216.34", 443),
                ),
            ),
        )
        raw_socket = mock.Mock()
        wrapped_socket = mock.Mock()
        wrap_calls = []

        class _FakeSSLContext:
            minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
            verify_mode = ssl.CERT_REQUIRED
            check_hostname = True

            def wrap_socket(self, sock, *, server_hostname=None):
                wrap_calls.append((sock, server_hostname))
                return wrapped_socket

        fake_context = _FakeSSLContext()
        with (
            mock.patch.object(
                executor_module.ssl,
                "create_default_context",
                return_value=fake_context,
            ),
            mock.patch.object(
                executor_module,
                "_connect_pinned_socket",
                return_value=raw_socket,
            ),
        ):
            connection = executor_module._open_pinned_connection(target, 5.0)

        self.assertGreaterEqual(fake_context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertEqual(wrap_calls, [(raw_socket, "example.com")])
        self.assertIs(connection.sock, wrapped_socket)

    def test_body_size_is_capped(self):
        with (
            mock.patch.object(executor_module, "_MAX_HTTP_BODY_BYTES", 9),
            self.assertRaisesRegex(ValueError, "larger than 9 bytes"),
        ):
            self._get("/end")
        with mock.patch.object(executor_module, "_MAX_HTTP_BODY_BYTES", 10):
            self.assertEqual(self._get("/end")["body"], "0123456789")


if __name__ == "__main__":
    unittest.main()
