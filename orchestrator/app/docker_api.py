"""Thin async client for the Docker Engine API over its unix socket.

We speak the Engine API directly rather than pulling in docker-py because that
library is synchronous — every container start would block the event loop — and
because the surface we need is small: create/start/stop/remove, inspect, list,
networks, and the tar archive endpoints used for workspace hydrate/snapshot.
"""
from __future__ import annotations

import json
from typing import Any, AsyncIterator

import httpx

from app.config import settings

# The Engine API version negotiated against. 1.43 ships with Docker 24+ and has
# everything we use; pinning avoids surprises when the daemon is upgraded.
API_VERSION = "v1.43"


class DockerError(RuntimeError):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message
        super().__init__(f"docker api {status}: {message}")


class DockerClient:
    def __init__(self, socket_path: str | None = None):
        self._socket = socket_path or settings.docker_socket
        transport = httpx.AsyncHTTPTransport(uds=self._socket)
        # The base_url host is ignored for unix sockets but httpx demands one.
        self._client = httpx.AsyncClient(
            transport=transport,
            base_url=f"http://localhost/{API_VERSION}",
            timeout=httpx.Timeout(60.0, read=300.0),
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kw) -> httpx.Response:
        resp = await self._client.request(method, path, **kw)
        if resp.status_code >= 400:
            try:
                msg = resp.json().get("message", resp.text)
            except Exception:  # noqa: BLE001
                msg = resp.text
            raise DockerError(resp.status_code, msg)
        return resp

    async def ping(self) -> bool:
        resp = await self._client.get("/_ping")
        return resp.status_code == 200

    async def version(self) -> dict:
        return (await self._request("GET", "/version")).json()

    # ── images ──────────────────────────────────────────────────────────────
    async def image_exists(self, name: str) -> bool:
        try:
            await self._request("GET", f"/images/{name}/json")
            return True
        except DockerError as exc:
            if exc.status == 404:
                return False
            raise

    async def pull_image(self, name: str) -> None:
        repo, _, tag = name.partition(":")
        await self._request(
            "POST", "/images/create",
            params={"fromImage": repo, "tag": tag or "latest"},
            timeout=httpx.Timeout(600.0, read=600.0),
        )

    # ── networks ────────────────────────────────────────────────────────────
    async def network_exists(self, name: str) -> bool:
        try:
            await self._request("GET", f"/networks/{name}")
            return True
        except DockerError as exc:
            if exc.status == 404:
                return False
            raise

    async def network_gateway(self, name: str) -> str | None:
        """The bridge's gateway address — i.e. the host, as seen from a sandbox.

        Lets a sandbox reach a service published on the host without depending
        on public DNS or on the host's own routing hairpinning back to itself.
        """
        try:
            info = (await self._request("GET", f"/networks/{name}")).json()
        except DockerError:
            return None
        for entry in ((info.get("IPAM") or {}).get("Config") or []):
            if entry.get("Gateway"):
                return entry["Gateway"]
        return None

    async def create_network(self, name: str, *, internal: bool = False) -> None:
        await self._request("POST", "/networks/create", json={
            "Name": name,
            "Driver": "bridge",
            # `internal` cuts off egress entirely. We leave it off by default —
            # package installs need the internet — and rely on host firewall
            # rules to block the link-local metadata endpoint and the VPC.
            "Internal": internal,
            "CheckDuplicate": True,
            "Labels": {"sagittra.role": "sandbox-network"},
            "Options": {
                # Keep sandboxes off the default bridge so they cannot reach
                # sibling infrastructure containers by IP.
                "com.docker.network.bridge.enable_icc": "false",
            },
        })

    async def create_isolated_network(self, name: str, labels: dict[str, str]) -> None:
        """A bridge with no way out. Not even the host has an address on it, so
        services listening on the host cannot be reached through it either."""
        spec = {"Name": name, "Driver": "bridge", "Internal": True, "Labels": labels}
        try:
            await self._request("POST", "/networks/create", json={
                **spec, "Options": {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"}})
        except DockerError as exc:
            if exc.status == 409:
                return
            # Engines before 28 spell it differently.
            await self._request("POST", "/networks/create", json={
                **spec, "Options": {"com.docker.network.bridge.inhibit_ipv4": "true"}})

    async def connect_network(self, name: str, container: str, aliases: list[str] | None = None) -> None:
        try:
            await self._request("POST", f"/networks/{name}/connect", json={
                "Container": container, "EndpointConfig": {"Aliases": aliases or []}})
        except DockerError as exc:
            if "already exists" not in exc.message:
                raise

    async def remove_network(self, name: str, members: list[str] | None = None) -> None:
        """Detach whatever is still on it, then remove it.

        Docker only lists running containers. `members` are detached even if they
        are stopped: otherwise they could not start again without this network.
        """
        try:
            info = (await self._request("GET", f"/networks/{name}")).json()
            for container in members or []:
                try:
                    await self._request("POST", f"/networks/{name}/disconnect",
                                        json={"Container": container, "Force": True})
                except DockerError:
                    pass  # it was not on it
            info = (await self._request("GET", f"/networks/{name}")).json()
            for container in info.get("Containers") or {}:
                await self._request("POST", f"/networks/{name}/disconnect",
                                    json={"Container": container, "Force": True})
            await self._request("DELETE", f"/networks/{name}")
        except DockerError as exc:
            if exc.status != 404:
                raise

    # ── containers ──────────────────────────────────────────────────────────
    async def create_container(self, name: str, spec: dict) -> str:
        resp = await self._request("POST", "/containers/create", params={"name": name}, json=spec)
        return resp.json()["Id"]

    async def start_container(self, cid: str) -> None:
        await self._request("POST", f"/containers/{cid}/start")

    async def stop_container(self, cid: str, timeout: int = 10) -> None:
        try:
            await self._request("POST", f"/containers/{cid}/stop", params={"t": timeout},
                                timeout=httpx.Timeout(timeout + 30.0))
        except DockerError as exc:
            # 304 = already stopped, 404 = already gone. Both are success for us.
            if exc.status not in (304, 404):
                raise

    async def remove_container(self, cid: str, force: bool = True) -> None:
        try:
            await self._request("DELETE", f"/containers/{cid}",
                                params={"force": "true" if force else "false", "v": "false"})
        except DockerError as exc:
            if exc.status != 404:
                raise

    async def inspect_container(self, cid: str) -> dict | None:
        try:
            return (await self._request("GET", f"/containers/{cid}/json")).json()
        except DockerError as exc:
            if exc.status == 404:
                return None
            raise

    async def list_containers(self, label: str | None = None, all_states: bool = True) -> list[dict]:
        filters: dict[str, list[str]] = {}
        if label:
            filters["label"] = [label]
        params = {"all": "true" if all_states else "false"}
        if filters:
            params["filters"] = json.dumps(filters)
        return (await self._request("GET", "/containers/json", params=params)).json()

    async def container_stats(self, cid: str) -> dict | None:
        """One stats sample, with a usable CPU delta.

        Deliberately NOT `one-shot`: that mode zeroes `precpu_stats`, so the
        CPU percentage computed from it is always garbage. Without it the
        daemon waits for a second sample (~1s) and returns a real delta.
        """
        try:
            resp = await self._request(
                "GET", f"/containers/{cid}/stats",
                params={"stream": "false"},
                timeout=httpx.Timeout(15.0, read=15.0),
            )
            return resp.json()
        except (DockerError, httpx.HTTPError):
            return None

    async def container_logs(self, cid: str, tail: int = 200) -> str:
        try:
            resp = await self._request("GET", f"/containers/{cid}/logs",
                                       params={"stdout": "true", "stderr": "true", "tail": str(tail)})
            # Multiplexed stream framing: 8-byte header per chunk. Strip it so
            # the caller gets readable text instead of control bytes.
            return _demux(resp.content)
        except DockerError:
            return ""

    # ── volumes ─────────────────────────────────────────────────────────────
    async def create_volume(self, name: str, labels: dict[str, str] | None = None) -> None:
        await self._request("POST", "/volumes/create", json={
            "Name": name,
            "Labels": labels or {},
        })

    async def remove_volume(self, name: str, force: bool = True) -> None:
        try:
            await self._request("DELETE", f"/volumes/{name}", params={"force": "true" if force else "false"})
        except DockerError as exc:
            if exc.status != 404:
                raise

    # ── archive (workspace hydrate / snapshot) ──────────────────────────────
    async def put_archive(self, cid: str, path: str, tar_bytes: bytes) -> None:
        """Extract a tar into `path` inside the container."""
        await self._request(
            "PUT", f"/containers/{cid}/archive",
            params={"path": path, "noOverwriteDirNonDir": "false"},
            content=tar_bytes,
            headers={"Content-Type": "application/x-tar"},
            timeout=httpx.Timeout(300.0, write=300.0),
        )

    async def get_archive(self, cid: str, path: str, max_bytes: int) -> bytes:
        """Stream a tar of `path` out of the container, bounded by max_bytes.

        Bounded because a sandbox is untrusted: without a ceiling, a crafted
        (or merely careless) workspace could stream until the orchestrator OOMs.
        """
        chunks: list[bytes] = []
        total = 0
        async with self._client.stream(
            "GET", f"/containers/{cid}/archive",
            params={"path": path},
            timeout=httpx.Timeout(300.0, read=300.0),
        ) as resp:
            if resp.status_code >= 400:
                await resp.aread()
                raise DockerError(resp.status_code, resp.text)
            async for chunk in resp.aiter_bytes(chunk_size=1 << 20):
                total += len(chunk)
                if total > max_bytes:
                    raise DockerError(413, f"archive exceeds {max_bytes} bytes")
                chunks.append(chunk)
        return b"".join(chunks)

    # ── exec ────────────────────────────────────────────────────────────────
    async def exec_run(self, cid: str, cmd: list[str], user: str | None = None) -> tuple[int, str]:
        create = await self._request("POST", f"/containers/{cid}/exec", json={
            "AttachStdout": True, "AttachStderr": True, "Cmd": cmd,
            **({"User": user} if user else {}),
        })
        eid = create.json()["Id"]
        started = await self._request("POST", f"/exec/{eid}/start", json={"Detach": False, "Tty": False},
                                      timeout=httpx.Timeout(300.0, read=300.0))
        out = _demux(started.content)
        info = (await self._request("GET", f"/exec/{eid}/json")).json()
        return int(info.get("ExitCode") or 0), out


def _demux(raw: bytes) -> str:
    """Decode Docker's multiplexed stdout/stderr framing into plain text."""
    out: list[bytes] = []
    i = 0
    while i + 8 <= len(raw):
        # header: [stream_type, 0,0,0, big-endian uint32 length]
        size = int.from_bytes(raw[i + 4:i + 8], "big")
        i += 8
        out.append(raw[i:i + size])
        i += size
    if not out:
        return raw.decode("utf-8", "replace")
    return b"".join(out).decode("utf-8", "replace")


_client: DockerClient | None = None


def get_docker() -> DockerClient:
    global _client
    if _client is None:
        _client = DockerClient()
    return _client


async def close_docker() -> None:
    global _client
    if _client is not None:
        await _client.close()
        _client = None
