"""A small WebSocket client on the standard library.

The connector has to run on any Python 3.9+ without installing anything.
Covers what it needs: text and binary messages, fragments, ping and close.
Safe to send from several threads; receive from one.

Reads and writes happen on different threads, and one TLS connection must not be
used by two threads at once. So the socket is non-blocking and each call into it
is made under a lock, which is never held while waiting.
"""
from __future__ import annotations

import base64
import hashlib
import os
import selectors
import socket
import ssl
import struct
import threading
from urllib.parse import urlsplit

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_MAX_MESSAGE = 64 * 1024 * 1024
_TEXT, _BINARY, _CLOSE, _PING, _PONG = 1, 2, 8, 9, 10


class Closed(ConnectionError):
    """The other side ended the connection."""


class Refused(ConnectionError):
    def __init__(self, status: int):
        super().__init__(f"refused with HTTP {status}")
        self.status = status


def tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    # Python from python.org on a Mac ships without root certificates, though
    # the system has them. Verification itself is never turned off.
    if not context.cert_store_stats()["x509_ca"] and os.path.exists("/etc/ssl/cert.pem"):
        context.load_verify_locations("/etc/ssl/cert.pem")
    return context


class WebSocket:
    def __init__(self, url: str, headers: dict | None = None, timeout: float = 60.0):
        parts = urlsplit(url)
        secure = parts.scheme in ("wss", "https")
        port = parts.port or (443 if secure else 80)
        sock = socket.create_connection((parts.hostname, port), timeout=20)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if secure:
                sock = tls_context().wrap_socket(sock, server_hostname=parts.hostname)
            key = base64.b64encode(os.urandom(16)).decode()
            path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
            lines = [f"GET {path} HTTP/1.1", f"Host: {parts.netloc.rpartition('@')[2]}", "Upgrade: websocket",
                     "Connection: Upgrade", f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
            lines += [f"{name}: {value}" for name, value in (headers or {}).items()]
            sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
            self._sock, self._timeout = sock, 20.0
            self._buffer = bytearray()
            self._io, self._lock = threading.Lock(), threading.Lock()
            sock.setblocking(False)
            status = int((self._line().split(b" ") + [b"0", b"0"])[1] or 0)
            answer = {}
            while (line := self._line().strip()):
                name, _, value = line.decode("latin-1").partition(":")
                answer[name.strip().lower()] = value.strip()
            if status != 101:
                raise Refused(status)
            expected = base64.b64encode(hashlib.sha1((key + _GUID).encode()).digest()).decode()
            if answer.get("sec-websocket-accept") != expected:
                raise Refused(status)
            self._timeout = timeout
        except BaseException:
            sock.close()
            raise

    # ── the socket ──────────────────────────────────────────────────────────
    def _call(self, operation, argument):
        """One socket call, repeated until it can go ahead."""
        while True:
            try:
                with self._io:
                    return operation(argument)
            except (ssl.SSLWantWriteError, ssl.SSLWantReadError, BlockingIOError) as wait:
                writing = isinstance(wait, ssl.SSLWantWriteError) or (
                    isinstance(wait, BlockingIOError) and operation == self._sock.send)
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(self._sock, selectors.EVENT_WRITE if writing else selectors.EVENT_READ)
                    if not selector.select(self._timeout):
                        raise TimeoutError("no answer for too long")
            except (ValueError, KeyError):
                raise Closed("connection closed")

    def _fill(self) -> None:
        if not (data := self._call(self._sock.recv, 65536)):
            raise Closed("connection lost")
        self._buffer += data

    def _line(self) -> bytes:
        while b"\n" not in self._buffer:
            if len(self._buffer) > 65536:
                raise Closed("unexpected answer")
            self._fill()
        return self._read(self._buffer.index(b"\n") + 1)

    def _read(self, size: int) -> bytes:
        while len(self._buffer) < size:
            self._fill()
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data

    # ── messages ────────────────────────────────────────────────────────────
    def send(self, message: str | bytes) -> None:
        if isinstance(message, str):
            self._frame(_TEXT, message.encode())
        else:
            self._frame(_BINARY, bytes(message))

    def _frame(self, opcode: int, payload: bytes) -> None:
        size = len(payload)
        head = bytes([0x80 | opcode])
        if size < 126:
            head += bytes([0x80 | size])
        elif size < 65536:
            head += b"\xfe" + struct.pack("!H", size)
        else:
            head += b"\xff" + struct.pack("!Q", size)
        mask = os.urandom(4)
        # XOR as one big integer: byte by byte is ~100x slower in Python.
        stream = (mask * (size // 4 + 1))[:size]
        masked = (int.from_bytes(payload, "big") ^ int.from_bytes(stream, "big")).to_bytes(size, "big")
        with self._lock:
            left = memoryview(head + mask + masked)
            while left:
                left = left[self._call(self._sock.send, left[:16384]):]

    def receive(self) -> str | bytes:
        """The next message. Raises Closed at the end, or TimeoutError."""
        kind, parts, total = 0, [], 0
        while True:
            first, second = self._read(2)
            opcode, size = first & 0x0F, second & 0x7F
            if size == 126:
                size = struct.unpack("!H", self._read(2))[0]
            elif size == 127:
                size = struct.unpack("!Q", self._read(8))[0]
            total += size
            if total > _MAX_MESSAGE:
                raise Closed("message too large")
            mask = self._read(4) if second & 0x80 else b""
            payload = self._read(size)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == _PING:
                self._frame(_PONG, payload)
            elif opcode == _CLOSE:
                raise Closed("closed by the other side")
            elif opcode != _PONG:
                kind = kind or opcode
                parts.append(payload)
                if first & 0x80:
                    data = b"".join(parts)
                    return data.decode("utf-8", "replace") if kind == _TEXT else data
            if opcode in (_PING, _PONG):
                total -= size

    def close(self) -> None:
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._sock.close()
