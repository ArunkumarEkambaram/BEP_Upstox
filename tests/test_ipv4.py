"""Upstox calls go out over IPv4 only (user, 7 Dec: the dual-stack server used IPv6 and Upstox refused every
Live order with UDAPI1154). Two local servers, one per address family; the host 'resolves' to IPv6 first."""
import os
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests  # noqa: E402

from brokers import upstox  # noqa: E402


def _server(family, host, answer):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *a):
            pass

    class S(HTTPServer):
        address_family = family
    srv = S((host, 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _ipv6_loopback():
    try:
        with socket.socket(socket.AF_INET6) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False


@unittest.skipUnless(_ipv6_loopback(), "no IPv6 loopback here")
class IPv4OnlyTest(unittest.TestCase):
    def setUp(self):
        self.v4 = _server(socket.AF_INET, "127.0.0.1", b"v4")
        self.v6 = _server(socket.AF_INET6, "::1", b"v6")
        p4, p6 = self.v4.server_address[1], self.v6.server_address[1]
        real = socket.getaddrinfo

        def fake(host, port, *a, **k):              # "dual.test": IPv6 first, then IPv4 (like api-hft.upstox.com)
            if host == "dual.test":
                return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", p6, 0, 0)),
                        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", p4))]
            return real(host, port, *a, **k)
        for p in (mock.patch("socket.getaddrinfo", fake),
                  mock.patch.dict(os.environ, {"NO_PROXY": "*", "no_proxy": "*"})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.v4.shutdown)
        self.addCleanup(self.v6.shutdown)

    def test_plain_requests_uses_ipv6_ipv4http_uses_ipv4(self):
        self.assertEqual(requests.get("http://dual.test/", timeout=5).text, "v6")     # the 7 Dec problem
        self.assertEqual(upstox.IPv4Http().request("GET", "http://dual.test/", timeout=5).text, "v4")


class SimulatedDualStackTest(unittest.TestCase):
    """For machines without IPv6 (like the cloud test container): urllib3's socket module is swapped for one
    where the host resolves IPv6 first and an IPv6 socket behaves like the real one on bind (CPython resolves the
    bind address with getaddrinfo(AF_INET6), which refuses '0.0.0.0') and records its connect attempts."""

    def setUp(self):
        import urllib3.util.connection as uc
        self.v4 = _server(socket.AF_INET, "127.0.0.1", b"v4")
        self.addCleanup(self.v4.shutdown)
        p4 = self.v4.server_address[1]
        self.connects6 = connects6 = []

        class Sock6:
            def setsockopt(self, *a):
                pass

            def settimeout(self, t):
                pass

            def bind(self, addr):
                socket.getaddrinfo(addr[0], addr[1], socket.AF_INET6, 0, 0, socket.AI_NUMERICHOST)

            def connect(self, sa):
                connects6.append(sa)
                raise ConnectionRefusedError("simulated IPv6 path")

            def close(self):
                pass

        class FakeSocketModule:
            def __getattr__(self, name):
                return getattr(socket, name)

            @staticmethod
            def socket(af, *a, **k):
                return Sock6() if af == socket.AF_INET6 else socket.socket(af, *a, **k)

            @staticmethod
            def getaddrinfo(host, port, *a, **k):
                if host == "dual.test":
                    return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2406:da1a::1", 443, 0, 0)),
                            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", p4))]
                return socket.getaddrinfo(host, port, *a, **k)
        for p in (mock.patch.object(uc, "socket", FakeSocketModule()),
                  mock.patch.object(uc, "allowed_gai_family", lambda: socket.AF_UNSPEC),
                  mock.patch.dict(os.environ, {"NO_PROXY": "*", "no_proxy": "*"})):
            p.start()
            self.addCleanup(p.stop)

    def test_plain_requests_tries_ipv6_first(self):
        self.assertEqual(requests.get("http://dual.test/", timeout=5).text, "v4")
        self.assertEqual(self.connects6, [("2406:da1a::1", 443, 0, 0)])     # the 7 Dec problem

    def test_ipv4http_never_connects_over_ipv6(self):
        self.assertEqual(upstox.IPv4Http().request("GET", "http://dual.test/", timeout=5).text, "v4")
        self.assertEqual(self.connects6, [])


class DefaultHttpTest(unittest.TestCase):
    def test_broker_default_http_is_ipv4(self):
        self.assertIsInstance(upstox.UpstoxBroker(lambda: "tok")._http, upstox.IPv4Http)
        self.assertIsInstance(upstox.UpstoxBroker(lambda: "tok", sandbox=True)._http, upstox.IPv4Http)


if __name__ == "__main__":
    unittest.main()
