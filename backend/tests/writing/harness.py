"""A real writing-mode project, minus the network.

Only S3, Postgres and the paid models are replaced. The live document, the broadcast to
other browsers, the approval pause and re-run, and LaTeX are the real thing: the bug that
scrambled users' papers sat in the one step the older tests faked.
"""
from __future__ import annotations

from pathlib import Path

from pycrdt import Doc, Map, Text

import app.services.s3_store as s3_store
from app.agent.tools import approval, toolkit_base
from app.config import settings
from app.services import collab_session
from app.services.collab_session import LATEX_FILES_KEY, CollabClient, CollabSession
from tests.conftest import OWNER, PROJECT, FakeS3Client, project_key

PAPERS = Path(__file__).parent / "papers"
NAMES = sorted(p.name for p in PAPERS.iterdir() if p.is_dir())
TEXT = (".tex", ".bib", ".csv")
ACCEPT, REJECT = {"decision": "accept"}, {"decision": "reject"}


def paper(name: str) -> dict[str, bytes]:
    root = PAPERS / name
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class Suspended(Exception):
    """What LangGraph does at an approval card: abandon the tool, re-run it on the answer."""


class Browser:
    """Someone with the project open: their own copy, fed only by what the server sends."""

    def __init__(self, session: CollabSession) -> None:
        self.session, self.doc = session, Doc()
        self.doc.apply_update(session.encode_state_as_update())
        session.add_client(CollabClient(ws=self, user_id="u", user_name="n", user_role="editor"))

    async def send_bytes(self, frame: bytes) -> None:
        self.doc.apply_update(frame[1:])

    async def send_text(self, _: str) -> None: ...

    def text(self, path: str) -> str:
        files = self.doc.get(LATEX_FILES_KEY, type=Map)
        return str(files[path]) if path in files else ""

    def type(self, path: str, after: str, typed: str) -> None:
        """Type straight after the first `after`, as a person would while the AI works."""
        current = self.text(path)
        at = len(current[: current.index(after) + len(after)].encode())
        before = self.doc.get_state()
        self.doc.get(LATEX_FILES_KEY, type=Map)[path].insert(at, typed)
        self.session.apply_update(self.doc.get_update(before))


class Project:
    def __init__(self, files: dict[str, bytes | str], *, opened: tuple[str, ...] | None = None,
                 active: str = "main.tex") -> None:
        """`opened` are the files someone has open. The rest exist only in storage, as in
        production. Default: the active file."""
        self.s3, self.active = FakeS3Client(), active
        for path, data in files.items():
            self.s3.seed(project_key(path), data)
        doc = Doc()
        live = doc.get(LATEX_FILES_KEY, type=Map)
        for path in (active,) if opened is None else opened:
            live[path] = Text(self.saved(path))
        self.session = CollabSession(PROJECT, OWNER, doc)
        self.session.use_unix_newlines()  # as get_or_create_session does
        self.browser = Browser(self.session)
        self.cards: list[dict] = []
        self._answer: dict | None = None

    def install(self, mp, storage) -> "Project":
        async def quiet(*a, **k): ...

        mp.setattr(s3_store, "_client", self.s3)
        mp.setattr(settings, "s3_bucket", "test", raising=False)
        mp.setattr(settings, "storage_dir", str(storage), raising=False)
        mp.setitem(collab_session._sessions, (PROJECT, "latex"), self.session)
        mp.setattr(CollabSession, "schedule_snapshot", lambda self: None)
        mp.setattr(approval, "_emit_status", quiet)
        return self

    # ── reading it back ──

    def saved(self, path: str) -> str:
        return self.s3.objects[project_key(path)].decode()

    def paths(self) -> list[str]:
        return [k.removeprefix(project_key("")) for k in self.s3.objects]

    def text(self, path: str = "") -> str:
        path = path or self.active
        return self.session.materialize_file_text(path) or self.saved(path)

    def assert_landed(self, expected: str, path: str = "") -> None:
        """The server, every open browser and nothing else agree on the text."""
        path = path or self.active
        assert self.text(path) == expected
        if self.session.has_file(path):
            assert self.browser.text(path) == expected

    # ── using it ──

    def interrupt(self, card: dict) -> dict:
        if self._answer is None:
            self.cards.append(card)
            raise Suspended
        answer, self._answer = self._answer, None
        return answer

    async def use(self, tool, *, answer: dict = ACCEPT, meanwhile=None, **args) -> str:
        """Call a tool; when it shows a card, let `meanwhile` happen, then answer it."""
        approval.set_run_context(OWNER, PROJECT, self.active, model="m")
        toolkit_base.set_run(toolkit_base.RunSettings(can_images=True))
        self._answer = None
        while True:
            try:
                return await tool.ainvoke(args)
            except Suspended:
                if meanwhile:
                    meanwhile()
                    meanwhile = None
                self._answer = answer

    async def read(self, path: str = "") -> str:
        return await self.use(approval.read_file, path=path or self.active)

    async def edit(self, old: str, new: str, path: str = "", **k) -> str:
        return await self.use(approval.edit_file, path=path or self.active, old_string=old, new_string=new, **k)

    async def compile(self) -> str:
        return await self.use(approval.compile_check)
