"""Blocking S3 calls on the event loop freeze every user's live answer, not just the caller."""
import asyncio
import time
import uuid
from types import SimpleNamespace

from app.routers import stats


class _Result:
    def __init__(self, rows=(), value=0):
        self._rows, self._value = rows, value

    def all(self):
        return self._rows

    def scalar(self):
        return self._value


class _DB:
    closed = False

    def __init__(self, projects):
        self.projects, self.first = projects, True

    async def execute(self, _q):
        first, self.first = self.first, False
        return _Result(self.projects if first else (), 0)

    async def close(self):
        self.closed = True


def test_dashboard_stats_keep_the_server_responsive(monkeypatch):
    projects = [SimpleNamespace(id=uuid.uuid4(), source=s) for s in ["writing"] * 8 + ["research"] * 4]
    db = _DB(projects)

    def slow_read(key):
        assert db.closed, "a pooled connection was held while waiting for S3"
        time.sleep(0.1)
        if key.endswith("main.tex"):
            return "two words"
        return '{"notes": [1], "messages": [{"role": "user"}, {"role": "assistant"}]}'

    monkeypatch.setattr(stats, "_s3_read_text", slow_read)

    async def go():
        worst, last, stop = 0.0, time.monotonic(), False

        async def heartbeat():
            nonlocal worst, last
            while not stop:
                await asyncio.sleep(0.005)
                now = time.monotonic()
                worst, last = max(worst, now - last), now

        hb = asyncio.create_task(heartbeat())
        out = await stats.get_dashboard_stats(user={"id": str(uuid.uuid4())}, db=db)
        stop = True
        await hb
        return out, worst

    out, worst = asyncio.run(go())
    assert out["writing"]["words"] == 16
    assert out["research"]["notes"] == 4
    assert out["research"]["conversations"] == 4
    assert worst < 0.09, f"event loop stalled for {worst:.2f}s"
