"""Regression tests for the sandbox runtime profile and workspace staging.

Both cases here were real bugs that testing found, and both failed *silently* —
which is why they get pinned rather than left to integration runs.

Run:
    pytest orchestrator/tests/test_runtime_profile.py
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings  # noqa: E402
from app.docker_runtime import build_container_spec, build_opencode_config  # noqa: E402
from app.workspace import _SNAPSHOT_TMP  # noqa: E402


def spec():
    return build_container_spec(
        sandbox_id="s1", user_id="u1", project_id="p1",
        image="sagittra-sandbox:dev", env={},
    )


# ── workspace snapshots ─────────────────────────────────────────────────────
def test_snapshot_is_not_staged_on_a_tmpfs_mount():
    """Docker's archive endpoint cannot read from a tmpfs mount.

    `GET /containers/{id}/archive` answers "Could not find the file" for a path
    that plainly exists inside the container when that path is under a tmpfs.
    Staging the snapshot in /tmp therefore made every snapshot fail silently,
    and a reaped sandbox lost all of its work.
    """
    tmpfs_mounts = spec()["HostConfig"]["Tmpfs"].keys()
    for mount in tmpfs_mounts:
        assert not _SNAPSHOT_TMP.startswith(mount.rstrip("/") + "/"), (
            f"snapshot staged at {_SNAPSHOT_TMP}, which is under the tmpfs mount "
            f"{mount} — the Docker archive API cannot read it back"
        )


# ── tmpfs exec ──────────────────────────────────────────────────────────────
def test_tmp_allows_execution():
    """Docker defaults tmpfs to noexec, which breaks real workloads.

    opencode's PTY unpacks a native library into /tmp and dlopen()s it; with
    noexec that fails with "failed to map segment from shared object" and the
    terminal never opens. pip and npm run build scripts from a temp dir too.
    """
    opts = spec()["HostConfig"]["Tmpfs"]["/tmp"]
    assert "exec" in opts.split(","), f"/tmp must be explicitly exec: got {opts!r}"
    assert "noexec" not in opts


def test_tmp_keeps_the_protections_that_still_matter():
    """nosuid/nodev are cheap and block setuid and device-node tricks."""
    opts = spec()["HostConfig"]["Tmpfs"]["/tmp"].split(",")
    assert "nosuid" in opts
    assert "nodev" in opts


# ── hardening profile ───────────────────────────────────────────────────────
def test_all_capabilities_are_dropped():
    host = spec()["HostConfig"]
    assert host["CapDrop"] == ["ALL"]
    assert not host["CapAdd"]
    assert host["Privileged"] is False


def test_no_new_privileges_is_set():
    assert "no-new-privileges:true" in spec()["HostConfig"]["SecurityOpt"]


def test_runs_as_an_unprivileged_user():
    assert spec()["User"] == "10001:10001"


def test_resources_are_bounded():
    host = spec()["HostConfig"]
    assert host["Memory"] > 0
    # Equal to Memory disables swap. Without it a memory-capped container
    # silently swaps instead of being killed, and one runaway build drags every
    # other sandbox on the host down with it.
    assert host["MemorySwap"] == host["Memory"]
    assert host["NanoCpus"] > 0
    assert host["PidsLimit"] > 0


def test_never_restarts_automatically():
    """A crash-looping sandbox should surface to the user, not churn quietly."""
    assert spec()["HostConfig"]["RestartPolicy"]["Name"] == "no"


def test_nothing_is_published_in_network_mode(monkeypatch):
    monkeypatch.setattr(settings, "connect_mode", "network")
    host = spec()["HostConfig"]
    assert host["PortBindings"] == {}
    assert host["PublishAllPorts"] is False


def test_published_mode_binds_loopback_only(monkeypatch):
    """The dev-only escape hatch must never bind a routable interface."""
    monkeypatch.setattr(settings, "connect_mode", "published")
    for bindings in spec()["HostConfig"]["PortBindings"].values():
        for binding in bindings:
            assert binding["HostIp"] == "127.0.0.1"


# ── sandbox config ──────────────────────────────────────────────────────────
def test_permissions_are_always_gated():
    """The gate is never disabled in the sandbox.

    Autonomous mode auto-replies in the backend driver instead. Keeping the
    sandbox-side policy identical means manual and autonomous share one code
    path, and a driver crash fails closed (the agent stalls) rather than open.
    """
    config = build_opencode_config("s1", gateway_token="t", model=None)
    assert config["permission"]["edit"] == "ask"
    assert config["permission"]["bash"] == "ask"
    assert config["permission"]["webfetch"] == "ask"


def test_provider_declares_its_models(monkeypatch):
    """opencode cannot resolve a model ref against a provider listing none —
    and it fails silently, with the session never starting a step."""
    monkeypatch.setattr(settings, "llm_gateway_url", "http://gateway/v1")
    config = build_opencode_config(
        "s1", gateway_token="t", model="sagittra/anthropic/claude-sonnet-5",
        models=["anthropic/claude-sonnet-5", "deepseek/deepseek-v4-flash-0731"],
    )
    declared = config["provider"]["sagittra"]["models"]
    assert set(declared) == {"anthropic/claude-sonnet-5", "deepseek/deepseek-v4-flash-0731"}
    # A coding agent that cannot call tools can only talk.
    assert all(m["tool_call"] for m in declared.values())


def test_no_model_is_pinned_without_a_provider(monkeypatch):
    """Pinning a model whose provider was never injected breaks every prompt."""
    monkeypatch.setattr(settings, "llm_gateway_url", "")
    config = build_opencode_config("s1", gateway_token=None, model="sagittra/some-model")
    assert "provider" not in config
    assert "model" not in config


def test_gateway_token_is_the_only_credential_in_the_sandbox(monkeypatch):
    """The provider key must never reach an untrusted container."""
    monkeypatch.setattr(settings, "llm_gateway_url", "http://gateway/v1")
    config = build_opencode_config("s1", gateway_token="scoped-token", model=None, models=["m"])
    options = config["provider"]["sagittra"]["options"]
    assert options["apiKey"] == "scoped-token"
    assert options["baseURL"] == "http://gateway/v1"


def test_sharing_is_disabled():
    """Sandbox contents are the user's source code."""
    config = build_opencode_config("s1", gateway_token=None, model=None)
    assert config["share"] == "disabled"
    assert config["autoshare"] is False


# ── gateway address ─────────────────────────────────────────────────────────
def test_gateway_host_placeholder_is_substituted():
    """A sandbox cannot resolve compose service names, so it addresses the host."""
    from app.docker_runtime import resolve_gateway_url
    assert resolve_gateway_url("http://{host}:8001/api/llm/v1", "172.20.0.1") == \
        "http://172.20.0.1:8001/api/llm/v1"


def test_gateway_url_without_placeholder_is_left_alone():
    """A real public URL still works unchanged."""
    from app.docker_runtime import resolve_gateway_url
    url = "https://api.example.com/api/llm/v1"
    assert resolve_gateway_url(url, "172.20.0.1") == url


def test_unresolvable_gateway_host_yields_no_url():
    """Better no provider than one pointed at the literal string '{host}'.

    An unsubstituted placeholder would be configured into the sandbox as a
    valid-looking URL and fail per-request with an opaque transport error.
    """
    from app.docker_runtime import resolve_gateway_url
    assert resolve_gateway_url("http://{host}:8001/api/llm/v1", None) == ""


def test_no_provider_is_injected_when_the_host_cannot_be_resolved(monkeypatch):
    monkeypatch.setattr(settings, "llm_gateway_url", "http://{host}:8001/api/llm/v1")
    config = build_opencode_config(
        "s1", gateway_token="t", model="sagittra/m", models=["m"], gateway_host=None,
    )
    assert "provider" not in config
    assert "model" not in config


def test_provider_uses_the_substituted_host(monkeypatch):
    monkeypatch.setattr(settings, "llm_gateway_url", "http://{host}:8001/api/llm/v1")
    config = build_opencode_config(
        "s1", gateway_token="t", model="sagittra/m", models=["m"], gateway_host="172.20.0.1",
    )
    assert config["provider"]["sagittra"]["options"]["baseURL"] == "http://172.20.0.1:8001/api/llm/v1"
