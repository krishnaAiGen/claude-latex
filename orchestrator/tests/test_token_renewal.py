"""A sandbox kept warm past its gateway token's lifetime must get a new one."""
import asyncio
import os
import sys
import time

import httpx
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings  # noqa: E402
from app.manager import SandboxManager, _started_at  # noqa: E402


class State:
    opencode_url = "http://box"

    def __init__(self, age):
        self.token_issued = time.time() - age


OLD = settings.gateway_token_max_age_seconds + 1


@pytest.mark.parametrize("age,status,active,expected", [
    (10, 200, {}, False),                 # still fresh
    (OLD, 200, {}, True),                 # stale and idle
    (OLD, 200, {"ses_1": {}}, False),     # stale but working: never interrupt
    (OLD, 500, {}, False),                # can't tell: leave it alone
])
def test_restart_only_when_stale_and_idle(age, status, active, expected):
    manager = SandboxManager.__new__(SandboxManager)

    async def go():
        transport = httpx.MockTransport(lambda _: httpx.Response(status, json={"data": active}))
        async with httpx.AsyncClient(transport=transport) as manager._http:
            return await manager._needs_new_token(State(age))

    assert asyncio.run(go()) is expected


def test_start_time_is_read_as_utc():
    assert _started_at({"State": {"StartedAt": "1970-01-01T00:01:40.123456789Z"}}) == 100
    assert abs(_started_at(None) - time.time()) < 5
