"""Save every running sandbox now: `python -m app.snapshot_all`, run before a backup."""
import sys

import httpx

from app.config import settings

with httpx.Client(base_url=f"http://localhost:{settings.port}", timeout=300,
                  headers={"Authorization": f"Bearer {settings.orchestrator_token}"}) as client:
    running = [s["sandbox_id"] for s in client.get("/sandboxes").json()["sandboxes"] if s["status"] == "ready"]
    failed = [s for s in running if not client.post(f"/sandboxes/{s}/snapshot").json().get("ok")]
if failed:
    print(f"Could not save {len(failed)} code project(s).", file=sys.stderr)
    sys.exit(1)
