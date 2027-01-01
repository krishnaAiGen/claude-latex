"""The gate decides what model-written code may reach from someone's own computer."""
import asyncio
import socket

import httpx
import pytest
from fastapi.testclient import TestClient

from app import local_gate as gate


@pytest.mark.parametrize("address, ok", [
    ("93.184.216.34", True), ("2606:2800:220:1::1", True),
    ("127.0.0.1", False), ("10.0.0.5", False), ("172.18.0.3", False), ("192.168.1.1", False),
    ("169.254.169.254", False), ("100.64.0.1", False), ("0.0.0.0", False), ("224.0.0.1", False),
    ("::1", False), ("fe80::1%eth0", False), ("fd00::1", False),
    ("::ffff:192.168.1.1", False), ("64:ff9b::c0a8:101", False), ("2002:c0a8:0101::", False),
])
def test_only_public_addresses(address, ok):
    assert gate.is_public(address) is ok


@pytest.mark.parametrize("host, port, mode, ok", [
    ("pypi.org", 443, "packages", True), ("PyPI.org.", 443, "packages", True),
    ("evil.example", 443, "packages", False), ("pypi.org.evil.example", 443, "packages", False),
    ("evilpypi.org", 443, "packages", False), ("upload.pypi.org", 443, "packages", False),
    ("example.com", 443, "all", True), ("example.com", 22, "all", False),
    ("pypi.org", 443, "off", False),
])
def test_names_and_ports(host, port, mode, ok):
    if ok:
        return gate.check_name(host, port, mode)
    with pytest.raises(gate.Denied):
        gate.check_name(host, port, mode)


def test_policy_file(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "POLICY_FILE", tmp_path / "internet")
    assert gate.policy() == "packages"  # not written yet
    gate.POLICY_FILE.write_text("all\n")
    assert gate.policy() == "all"
    gate.POLICY_FILE.write_text("nonsense")
    assert gate.policy() == "off"


async def _through(raw: bytes) -> bytes:
    server = await asyncio.start_server(gate.handle_proxy, "127.0.0.1", 0)
    async with server:
        reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname())
        writer.write(raw)
        answer = await asyncio.wait_for(reader.read(), 10)
        writer.close()
    return answer


@pytest.mark.parametrize("target", ["localhost:443", "router.home:443", "[::1]:443", "127.0.0.1:443", "2130706433:443"])
def test_private_targets_are_refused_even_with_the_internet_open(monkeypatch, target):
    monkeypatch.setattr(gate, "policy", lambda: "all")
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *args, **kw: real(
        "192.168.1.1" if host == "router.home" else host, *args, **kw))
    answer = asyncio.run(_through(f"CONNECT {target} HTTP/1.1\r\n\r\n".encode()))
    assert answer.startswith(b"HTTP/1.1 403"), answer


def test_one_private_answer_among_public_ones_is_enough_to_refuse(monkeypatch):
    async def lookup(self, host, port, **kw):
        return [(0, 0, 0, "", ("93.184.216.34", port)), (0, 0, 0, "", ("10.0.0.1", port))]
    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", lookup)
    with pytest.raises(gate.Denied):
        asyncio.run(gate.public_address("mixed.example", 443))


@pytest.mark.parametrize("raw", [b"GET / HTTP/1.1\r\n\r\n", b"GET ftp://a/b HTTP/1.1\r\n\r\n", b"nonsense\r\n\r\n", b"CONNECT :x HTTP/1.1\r\n\r\n"])
def test_bad_requests(raw):
    assert asyncio.run(_through(raw)).startswith(b"HTTP/1.1 400")


def test_an_allowed_site_is_relayed_in_both_directions(monkeypatch):
    async def main():
        seen = []

        async def site(reader, writer):
            seen.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(b"HTTP/1.1 200 OK\r\n\r\nhello")
            writer.close()

        async def here(host, port):
            return "127.0.0.1"
        upstream = await asyncio.start_server(site, "127.0.0.1", 0)
        port = upstream.sockets[0].getsockname()[1]
        monkeypatch.setattr(gate, "policy", lambda: "all")
        monkeypatch.setattr(gate, "PORTS", {port})
        monkeypatch.setattr(gate, "public_address", here)
        async with upstream:
            answer = await _through(
                f"GET http://site.example:{port}/p?q=1 HTTP/1.1\r\nHost: other\r\nProxy-Authorization: x\r\nX-A: 1\r\n\r\n".encode())
        return seen[0], answer
    request, answer = asyncio.run(main())
    assert answer.endswith(b"hello")
    assert request.startswith(b"GET /p?q=1 HTTP/1.1\r\nHost: site.example") and b"X-A: 1" in request
    assert b"other" not in request and b"Proxy" not in request


def test_only_the_model_endpoint_is_passed_on(monkeypatch):
    calls = []

    def handle(request):
        calls.append((request.method, str(request.url), request.headers["authorization"], request.headers["host"]))
        return httpx.Response(200, json={"ok": 1})
    monkeypatch.setattr(gate, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    client = TestClient(gate.app)  # no `with`: the proxy port stays closed
    headers = {"Authorization": "Bearer t"}
    assert client.post("/llm/v1/chat/completions", json={}, headers=headers).json() == {"ok": 1}
    for path in ("/api/local/session", "/llm/v1/../../local/session", "/llm/v1/chat/completions/../../../../local/session",
                 "/llm/v1/%2e%2e/%2e%2e/local/settings", "/api/projects"):
        assert client.post(path, json={}, headers=headers).status_code in (404, 405), path
    assert calls == [("POST", "http://backend:8000/api/llm/v1/chat/completions", "Bearer t", "localhost")]
