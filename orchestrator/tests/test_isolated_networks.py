"""The local edition's sandboxes: a network each, and snapshots in a folder."""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import workspace  # noqa: E402
from app.config import settings  # noqa: E402
from app.docker_api import DockerError  # noqa: E402
from app.docker_runtime import SandboxRuntime, _proxy_env, build_container_spec, extract_ip  # noqa: E402


class FakeDocker:
    def __init__(self):
        self.calls, self.archives = [], {}

    def __getattr__(self, name):
        async def call(*args, **kw):
            self.calls.append((name, *args))
            return {"network_exists": False}.get(name)
        return call

    async def get_archive(self, cid, path, limit):
        if path not in self.archives:
            raise DockerError(404, "no such file")
        return self.archives[path]

    async def list_containers(self, label=None, all_states=True):
        return [{"Names": ["/mine-abc"]}, {"Names": ["/sbx-abc"]}]


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    for name, value in {"isolate_networks": True, "gate_container": "gate-1", "container_prefix": "mine",
                        "sandbox_proxy_url": "http://gate:8902", "snapshot_dir": str(tmp_path)}.items():
        monkeypatch.setattr(settings, name, value)
    return FakeDocker()


def test_the_container_is_only_on_its_own_network(isolated):
    spec = build_container_spec(sandbox_id="abc", user_id="u", project_id="p", image="i", env={})
    assert spec["HostConfig"]["NetworkMode"] == "mine-net-abc"
    assert list(spec["NetworkingConfig"]["EndpointsConfig"]) == ["mine-net-abc"]


def test_hosted_sandboxes_are_unchanged():
    spec = build_container_spec(sandbox_id="abc", user_id="u", project_id="p", image="i", env={})
    assert spec["HostConfig"]["NetworkMode"] == settings.sandbox_network
    assert _proxy_env() == {}


def test_joining_brings_the_gate_and_stopping_gives_the_network_back(isolated):
    runtime = SandboxRuntime(isolated)
    asyncio.run(runtime.join_network("abc"))
    names = [c[0] for c in isolated.calls]
    assert names == ["network_exists", "create_isolated_network", "connect_network", "connect_network"]
    assert isolated.calls[-1] == ("connect_network", "mine-net-abc", "gate-1", ["gate"])
    isolated.calls.clear()
    asyncio.run(runtime.stop("abc"))
    assert isolated.calls[:2] == [("stop_container", "mine-abc"), ("remove_container", "mine-abc")]
    name, network, members = isolated.calls[2]
    # Named, because Docker does not list a gate that is stopped.
    assert (name, network) == ("remove_network", "mine-net-abc") and "gate-1" in members
    assert not any("volume" in c[0] for c in isolated.calls)


def test_sandboxes_of_another_install_are_left_alone(isolated):
    assert asyncio.run(SandboxRuntime(isolated).list_sandboxes()) == [{"Names": ["/mine-abc"]}]


def test_the_address_comes_from_the_sandbox_network(isolated):
    info = {"Config": {"Labels": {"sagittra.sandbox_id": "abc"}},
            "NetworkSettings": {"Networks": {"other": {"IPAddress": "1.1.1.1"}, "mine-net-abc": {"IPAddress": "172.20.0.2"}}}}
    assert extract_ip(info) == "172.20.0.2"


def test_snapshots_and_chats_round_trip_and_are_forgotten(isolated, tmp_path):
    async def main():
        assert await workspace.s3_download("u", "p") is None
        assert await workspace.s3_upload("u", "p", b"work")
        assert await workspace.s3_download("u", "p") == b"work"
        sid = workspace.sandbox_id_for("u", "p")
        isolated.archives[workspace._CHATS_PATH] = b"chats"
        await workspace.save_chats(isolated, sid)
        await workspace.restore_chats(isolated, "new", sid)
        assert isolated.calls[-1] == ("put_archive", "new", "/home/sandbox/.local/share", b"chats")
        # A home that already has conversations keeps them.
        isolated.calls.clear()
        isolated.archives[f"{workspace._CHATS_PATH}/opencode.db"] = b"newer"
        await workspace.restore_chats(isolated, "old", sid)
        assert isolated.calls == []
        await workspace.forget_snapshot(sid)
    asyncio.run(main())
    assert list(tmp_path.iterdir()) == []
