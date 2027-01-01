"""The only way out of a code sandbox in the local edition.

A sandbox runs code that a model wrote, on someone's own computer. It sits on a
network with no route anywhere, next to this process, which offers two things:

  :8901  the model endpoint. Exactly two paths of the app's API are passed on. The
         rest of that API has no password here, so it must not be reachable.
  :8902  an HTTP proxy to the internet. Never to the home network or this computer,
         and by default only to sites that serve packages.
"""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import os
import socket
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

BACKEND_LLM = os.environ.get("BACKEND_LLM_URL", "http://backend:8000/api/llm/v1")
# Written by the app when the user saves Settings: off | packages | all
POLICY_FILE = Path(os.environ.get("SANDBOX_INTERNET_FILE", "/gate/internet"))
PROXY_PORT = 8902

OFF, PACKAGES, ALL = "off", "packages", "all"
PORTS = {80, 443}
# Sites that hand out packages. GitHub and Hugging Face are left out because anyone
# can also upload there, which would make them a way to carry files out. (npm takes
# uploads under the same name too, but only from someone with an npm account.)
PACKAGE_HOSTS = {
    "pypi.org", "files.pythonhosted.org",
    "registry.npmjs.org", "registry.yarnpkg.com", "nodejs.org",
    "static.crates.io", "index.crates.io",
    "proxy.golang.org", "sum.golang.org",
    "repo.anaconda.com", "conda.anaconda.org",
    "download.pytorch.org",
}
_MAX_HEAD = 64 * 1024
_IDLE_SECONDS = 300


# ── model endpoint ───────────────────────────────────────────────────────────
@contextlib.asynccontextmanager
async def _lifespan(_: FastAPI):
    server = await asyncio.start_server(handle_proxy, "0.0.0.0", PROXY_PORT, limit=_MAX_HEAD)
    async with server:
        yield


app = FastAPI(title="Sagitra sandbox gate", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
# A local model may take minutes to start answering. The backend has its own limits.
_client = httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10.0), trust_env=False)


async def _forward(request: Request, path: str):
    headers = {"Authorization": request.headers.get("authorization", ""), "Content-Type": "application/json",
               "Host": "localhost"}  # the backend answers to its own name only
    try:
        resp = await _client.send(_client.build_request(
            request.method, f"{BACKEND_LLM}/{path}", content=await request.body(), headers=headers), stream=True)
    except httpx.HTTPError:
        return JSONResponse(status_code=502, content={"error": {"message": "Sagitra is not answering.", "code": 502}})

    async def body():
        try:
            async for chunk in resp.aiter_bytes():
                yield chunk
        except httpx.HTTPError:
            pass  # the agent sees a cut stream and reports it
        finally:
            await resp.aclose()

    return StreamingResponse(body(), resp.status_code, media_type=resp.headers.get("content-type"))


@app.post("/llm/v1/chat/completions")
async def chat_completions(request: Request):
    return await _forward(request, "chat/completions")


@app.get("/llm/v1/models")
async def models(request: Request):
    return await _forward(request, "models")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


# ── internet proxy ───────────────────────────────────────────────────────────
class Denied(Exception):
    pass


def policy() -> str:
    try:
        value = POLICY_FILE.read_text("utf-8").strip()
    except OSError:
        return PACKAGES
    return value if value in (OFF, PACKAGES, ALL) else OFF


def check_name(host: str, port: int, mode: str) -> None:
    if mode == OFF:
        raise Denied("Internet access for code is switched off in Sagitra's settings.")
    if port not in PORTS:
        raise Denied(f"Port {port} is not open to sandboxes.")
    if mode == PACKAGES and host.lower().rstrip(".") not in PACKAGE_HOSTS:
        raise Denied(f"{host} is not a package site. Allow all public sites in Sagitra's settings to reach it.")


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        # An IPv4 address can be written inside an IPv6 one.
        inner = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if inner is not None or ip in ipaddress.ip_network("64:ff9b::/96"):
            return False
    return ip.is_global and not ip.is_multicast


async def public_address(host: str, port: int) -> str:
    """Look the name up once and use that answer, so it cannot change after the check."""
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise Denied(f"{host} could not be found.") from exc
    addresses = [info[4][0] for info in found]
    if not addresses or not all(is_public(a) for a in addresses):
        raise Denied(f"{host} is on a private network.")
    return addresses[0]


def _split(target: str) -> tuple[str, int]:
    parts = urlsplit(f"//{target}")
    if not parts.hostname:
        raise ValueError(target)
    return parts.hostname, parts.port or 443


async def handle_proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    upstream = None
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        request_line, _, rest = head.partition(b"\r\n")
        method, target, _ = request_line.decode("latin-1").split(" ", 2)
        if method == "CONNECT":
            host, port = _split(target)
        else:
            url = urlsplit(target)
            if url.scheme != "http" or not url.hostname:
                raise ValueError(target)
            host, port = url.hostname, url.port or 80
        check_name(host, port, policy())
        address = await public_address(host, port)
        upstream_reader, upstream = await asyncio.wait_for(asyncio.open_connection(address, port), 15)
        if method == "CONNECT":
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        else:
            path = (url.path or "/") + (f"?{url.query}" if url.query else "")
            kept = [line for line in rest.split(b"\r\n") if line and not line.lower().startswith(
                (b"proxy-", b"connection:", b"host:"))]
            lines = [f"{method} {path} HTTP/1.1".encode("latin-1"), f"Host: {url.netloc}".encode("latin-1"),
                     b"Connection: close", *kept]
            upstream.write(b"\r\n".join(lines) + b"\r\n\r\n")
        await _relay(reader, upstream, upstream_reader, writer)
    except Denied as exc:
        print(f"[gate] refused: {exc}", flush=True)
        await _refuse(writer, 403, str(exc))
    except (ValueError, asyncio.LimitOverrunError):
        await _refuse(writer, 400, "Bad request")
    except (OSError, TimeoutError, asyncio.IncompleteReadError):
        await _refuse(writer, 502, "The site did not answer")
    finally:
        for stream in (upstream, writer):
            if stream is not None:
                stream.close()


async def _refuse(writer: asyncio.StreamWriter, status: int, message: str) -> None:
    body = f"{message}\n".encode()
    with contextlib.suppress(OSError):
        writer.write(f"HTTP/1.1 {status} Refused\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
                     "Connection: close\r\n\r\n".encode() + body)
        await writer.drain()


async def _relay(reader, upstream, upstream_reader, writer) -> None:
    """Copy both ways until the site has finished, or nothing has moved for a while."""
    loop = asyncio.get_running_loop()
    last = loop.time()

    async def copy(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
        nonlocal last
        while data := await source.read(64 * 1024):
            last = loop.time()
            sink.write(data)
            await sink.drain()
        with contextlib.suppress(OSError, RuntimeError):
            sink.write_eof()

    up, down = asyncio.create_task(copy(reader, upstream)), asyncio.create_task(copy(upstream_reader, writer))
    try:
        while not down.done() and loop.time() - last < _IDLE_SECONDS:
            await asyncio.wait({down}, timeout=10)
    finally:
        up.cancel()
        down.cancel()
        await asyncio.gather(up, down, return_exceptions=True)
