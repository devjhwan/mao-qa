"""A stand-in for an HTTPS API that a project calls at a fixed address (e.g. https://api.anthropic.com).

The project is started with HTTPS_PROXY pointing at `FakeHttps.proxy_url` and SSL_CERT_FILE at `FakeHttps.ca_file`.
The proxy answers CONNECT for the faked hosts, ends TLS itself with a certificate of its own test CA, and answers each
request with what the test queued; every other host is refused (403 to the CONNECT). Certificates are made with the
openssl command line, so nothing beyond the standard library is needed.
"""

import socket
import socketserver
import ssl
import subprocess
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

LEAF_EXTENSIONS = """basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
subjectAltName = {names}
"""


def make_certificates(directory: Path, hosts: Iterable[str]) -> tuple[Path, Path, Path]:
    """A test CA and a server certificate for `hosts` signed by it: (ca.pem, server.pem, server.key)."""
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    ca_key, ca, key, csr, crt, ext = (d / n for n in ("ca.key", "ca.pem", "server.key", "server.csr", "server.pem",
                                                      "server.ext"))
    ext.write_text(LEAF_EXTENSIONS.format(names=", ".join(f"DNS:{h}" for h in hosts)))

    def openssl(*args: str) -> None:
        subprocess.run(["openssl", *args], check=True, capture_output=True)

    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(ca_key), "-out", str(ca), "-days", "2",
            "-subj", "/CN=mao-qa test CA", "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(csr), "-subj", "/CN=fake")
    openssl("x509", "-req", "-in", str(csr), "-CA", str(ca), "-CAkey", str(ca_key), "-CAcreateserial",
            "-out", str(crt), "-days", "2", "-extfile", str(ext))
    return ca, crt, key


@dataclass
class Answer:
    status: int = 200
    body: bytes | str = b"{}"
    headers: dict[str, str] = field(default_factory=lambda: {"Content-Type": "application/json"})
    hold: threading.Event | None = None  # answer only once this is set


@dataclass
class Request:
    host: str
    method: str
    path: str
    headers: dict[str, str]
    body: bytes
    at: float


class FakeHttps:
    """The proxy and the queue of answers. `answer` decides when the queue is empty (default 200 `{}`)."""

    def __init__(self, workdir: Path, hosts: Iterable[str]) -> None:
        self.hosts = frozenset(hosts)
        self.ca_file, cert, key = make_certificates(workdir, self.hosts)
        self._tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._tls.load_cert_chain(cert, key)
        self._lock = threading.Lock()
        self._queue: list[Answer] = []
        self.answer: Callable[[Request], Answer] = lambda request: Answer()
        self.requests: list[Request] = []
        fake = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                fake._handle(self.request)

        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.proxy_url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def queue(self, *answers: Answer) -> None:
        with self._lock:
            self._queue.extend(answers)

    def reset(self) -> None:
        with self._lock:
            self._queue.clear()
            self.requests.clear()

    def wait_for_requests(self, count: int, timeout: float = 15) -> list[Request]:
        deadline = time.monotonic() + timeout
        while len(self.requests) < count and time.monotonic() < deadline:
            time.sleep(0.05)
        return list(self.requests)

    # --- one connection

    def _handle(self, sock: socket.socket) -> None:
        sock.settimeout(30)
        head, _ = _read_head(sock)
        if not head:
            return
        method, target = head[0].split(" ")[:2]
        host = target.rsplit(":", 1)[0]
        if method != "CONNECT" or host not in self.hosts:
            sock.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        sock.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
        try:
            tls = self._tls.wrap_socket(sock, server_side=True)
        except (ssl.SSLError, OSError):
            return
        with tls:
            lines, rest = _read_head(tls)
            if not lines:
                return
            headers = {k.strip().lower(): v.strip() for k, v in (line.split(":", 1) for line in lines[1:] if ":" in line)}
            body = rest
            while len(body) < int(headers.get("content-length", "0")):
                chunk = tls.recv(65536)
                if not chunk:
                    break
                body += chunk
            req_method, path = lines[0].split(" ")[:2]
            request = Request(host, req_method, path, headers, body, time.time())
            with self._lock:
                self.requests.append(request)
                answer = self._queue.pop(0) if self._queue else None
            if answer is None:
                answer = self.answer(request)
            if answer.hold is not None:
                answer.hold.wait(30)
            data = answer.body.encode() if isinstance(answer.body, str) else answer.body
            out = [f"HTTP/1.1 {answer.status} X", f"Content-Length: {len(data)}", "Connection: close",
                   *(f"{k}: {v}" for k, v in answer.headers.items())]
            try:
                tls.sendall(("\r\n".join(out) + "\r\n\r\n").encode() + data)
            except OSError:
                pass


def _read_head(sock) -> tuple[list[str], bytes]:
    data = b""
    while b"\r\n\r\n" not in data:
        try:
            chunk = sock.recv(65536)
        except OSError:
            return [], b""
        if not chunk:
            return [], b""
        data += chunk
    head, rest = data.split(b"\r\n\r\n", 1)
    return head.decode("latin-1").split("\r\n"), rest
