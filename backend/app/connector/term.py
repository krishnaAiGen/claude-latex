"""What this program looks like in a terminal.

Colours, spinners and the status line appear only in a real terminal; into a
file or a pipe the same words are written plainly. Everything that may come
from the web goes through `clean`, so it can't rewrite what is on the screen.
"""
import atexit
import os
import shutil
import sys
import threading
import time

_TTY = sys.stdout.isatty() and os.environ.get("TERM", "dumb") != "dumb"
_COLOR = _TTY and "NO_COLOR" not in os.environ
_FANCY = (sys.stdout.encoding or "").lower().replace("-", "") == "utf8"

# 256 colours: every terminal in use has them, unlike 24-bit colour.
_STYLES = {"accent": "38;5;75", "ok": "38;5;78", "warn": "38;5;221", "bad": "38;5;203",
           "violet": "38;5;141", "dim": "38;5;245", "bold": "1"}
_GLYPHS = {"ok": ("✔", "+"), "warn": ("▲", "!"), "bad": ("✖", "x"), "ask": ("?", "?"), "run": ("▸", ">"),
           "note": ("•", "-"), "on": ("●", "*"), "off": ("○", "o"), "logo": ("✦", "*")}
_SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if _FANCY else "|/-\\"


def clean(text) -> str:
    return "".join(c if c.isprintable() or c == "\n" else "?" for c in str(text))


def paint(text: str, *styles: str) -> str:
    if not _COLOR or not text:
        return text
    return f"\x1b[{';'.join(_STYLES[s] for s in styles)}m{text}\x1b[0m"


def glyph(name: str, style: str = "") -> str:
    return paint(_GLYPHS[name][0 if _FANCY else 1], *([style] if style else []))


def _columns() -> int:
    # Some terminals say 0, and older Pythons pass that on.
    return shutil.get_terminal_size((80, 24)).columns or 80


class _Screen:
    """Finished lines, and below them one line that keeps changing."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._live = None  # a function returning that line, or None
        self._thread = None

    def write(self, line: str) -> None:
        with self._lock:
            if self._live and _TTY:
                sys.stdout.write("\r\x1b[2K")
            sys.stdout.write(line + "\n")
            self._draw()
            sys.stdout.flush()

    def live(self, line) -> None:
        """Keep showing `line()` at the bottom; None to stop."""
        if not _TTY:
            return
        with self._lock:
            sys.stdout.write("\r\x1b[2K" + ("\x1b[?25l" if line else "\x1b[?25h"))
            self._live = line
            self._draw()
            sys.stdout.flush()
            if line and not self._thread:
                self._thread = threading.Thread(target=self._animate, daemon=True)
                self._thread.start()

    def _draw(self) -> None:
        if self._live and _TTY:
            sys.stdout.write("\r\x1b[2K" + self._live())

    def _animate(self) -> None:
        while True:
            time.sleep(0.09)
            with self._lock:
                if self._live:
                    self._draw()
                    sys.stdout.flush()


_screen = _Screen()
atexit.register(_screen.live, None)


def _fit(text: str, room: int) -> str:
    return text if len(text) <= room else text[:max(0, room - 1)] + ("…" if _FANCY else "~")


# ── lines ────────────────────────────────────────────────────────────────────
def say(message: str = "", *styles: str) -> None:
    _screen.write("\n".join(paint(line, *styles) for line in clean(message).split("\n")))


def marked(kind: str, message: str) -> None:
    """A line with a ✔, ▲, ✖ or • before it."""
    first, *rest = clean(message).split("\n")
    style = kind if kind in ("ok", "warn", "bad") else "dim"
    _screen.write("\n".join([f"  {glyph(kind, style)} {first}", *(f"    {line}" for line in rest)]))


def pairs(rows: list) -> None:
    width = max(len(name) for name, _ in rows)
    for name, value in rows:
        _screen.write(f"  {paint(name.ljust(width), 'dim')}  {paint(clean(value), 'bold')}")


def activity(verb: str, detail: str = "", style: str = "accent") -> None:
    """Something the web page had this computer do. Never shortened."""
    stamp = paint(time.strftime("%H:%M:%S"), "dim")
    _screen.write(f"  {stamp}  {glyph('run', style)} {paint(verb.ljust(9), style)} {clean(detail)}".rstrip())


def ask(question: str) -> str:
    hint = ""
    if question.rstrip().endswith("[y/N]"):
        question, hint = question.rstrip()[:-5], paint("[y/N] ", "dim")
    return input(f"  {glyph('ask', 'accent')} {paint(clean(question), 'bold')}{hint}").strip()


def banner() -> None:
    shades = (75, 75, 111, 111, 147, 147, 183)
    name = "".join(f"\x1b[1;38;5;{c}m{letter}" for letter, c in zip("Sagitra", shades)) + "\x1b[0m" if _COLOR else "Sagitra"
    about = "Run your code project on this computer"
    if not _TTY or not _FANCY or _columns() < len(about) + 8:
        say(f"Sagitra - {about}")
        return
    room = len(about) + 4
    edge = lambda text: paint(text, "dim")  # noqa: E731
    _screen.write(f"\n  {edge('╭' + '─' * room + '╮')}"
                  f"\n  {edge('│')}  {glyph('logo', 'accent')} {name}{' ' * (room - 11)}{edge('│')}"
                  f"\n  {edge('│')}  {paint(about, 'dim')}  {edge('│')}"
                  f"\n  {edge('╰' + '─' * room + '╯')}\n")


# ── things that take a while ─────────────────────────────────────────────────
class working:
    """with working("Copying files") as step: … step.done("12 files copied")"""

    def __init__(self, label: str) -> None:
        self._label, self._result = clean(label), None
        self._part, self._detail = None, ""

    def __enter__(self) -> "working":
        if _TTY:
            _screen.live(self._line)
        else:
            say(f"{self._label}…")
        return self

    def _line(self) -> str:
        frame = _SPIN[int(time.monotonic() * 11) % len(_SPIN)]
        room = _columns() - 6
        if self._part is None:
            return f"  {paint(frame, 'accent')} {_fit(self._label, room)}"
        bar = min(28, max(0, room - len(self._label) - len(self._detail) - 4))
        full = round(bar * self._part)
        on, off = ("━", "━") if _FANCY else ("#", ".")
        return (f"  {paint(frame, 'accent')} {_fit(self._label, room)}  "
                f"{paint(on * full, 'accent')}{paint(off * (bar - full), 'dim') if _COLOR else ' ' * (bar - full)}"
                f"  {paint(_fit(self._detail, max(0, room - len(self._label) - bar - 4)), 'dim')}")

    def progress(self, part: float, detail: str = "") -> None:
        self._part, self._detail = min(1.0, part), detail

    def done(self, result: str) -> None:
        self._result = result

    def __exit__(self, kind, *_) -> None:
        _screen.live(None)
        if kind is None:
            marked("ok", self._result or self._label)


# ── the status line while connected ──────────────────────────────────────────
def _since(start: float) -> str:
    minutes = int(time.monotonic() - start) // 60
    return f"{minutes // 60}h {minutes % 60}m" if minutes >= 60 else f"{minutes}m" if minutes else "just now"


def connected(project: str) -> None:
    start, project = time.monotonic(), clean(project).replace("\n", " ")

    def line() -> str:
        beat = "ok" if time.monotonic() % 2 < 1.4 else "dim"
        rest = _fit(f"{project} · {_since(start)} · Ctrl-C to stop", _columns() - 16)
        return f"  {glyph('on', beat)} {paint('Connected', 'ok')}  {paint(rest, 'dim')}"
    _screen.live(line)


def waiting(reason: str, seconds: float) -> None:
    """Count down to the next try."""
    if not _TTY:
        say(f"Not connected ({reason}). Trying again in {seconds}s…")
        time.sleep(seconds)
        return
    end, reason = time.monotonic() + seconds, clean(reason).replace("\n", " ")

    def line() -> str:
        left = max(1, int(end - time.monotonic() + 0.99))
        text = _fit(f"{reason} · trying again in {left}s", _columns() - 20)
        return f"  {glyph('off', 'warn')} {paint('Not connected', 'warn')}  {paint(text, 'dim')}"
    _screen.live(line)
    time.sleep(seconds)


def quiet() -> None:
    """Take the status line away."""
    _screen.live(None)
