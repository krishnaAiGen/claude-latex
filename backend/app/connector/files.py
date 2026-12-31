"""Copying a project between the cloud and a computer.

The same code runs in three places: on the user's computer, inside the cloud
sandbox (sent there as a script, so it must stay small and self-contained) and
in the backend, which only reads archives.

Nothing is ever silently lost. `apply` replaces or removes a file only if it is
exactly what was there at the last copy; anything edited since is kept too.
"""
import gzip
import hashlib
import io
import json
import os
import tarfile

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache",
             ".next", ".ruff_cache", ".turbo", ".cache", ".ipynb_checkpoints", ".sagitra-sync"}
MAX_FILE = 5 * 1024 * 1024
MAX_TOTAL = 40 * 1024 * 1024
NOTE = ".sagitra-sync.json"  # archive member listing what was left out


def is_secret(name):
    name = name.lower()
    return (name == ".env" or (name.startswith(".env.") and not name.endswith(("example", "sample", "template")))
            or name.endswith((".pem", ".key", ".p12", ".pfx"))
            or name in ("id_rsa", "id_ed25519", "id_ecdsa", ".netrc", ".npmrc", ".pypirc", "credentials.json"))


def archive(root, with_secrets=True):
    """(tar.gz of the project's files, paths left out). Small files go first."""
    found, left_out = [], []
    for here, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not os.path.islink(os.path.join(here, d))]
        for name in names:
            full = os.path.join(here, name)
            path = os.path.relpath(full, root).replace(os.sep, "/")
            if os.path.islink(full) or not os.path.isfile(full) or path == NOTE:
                continue
            size = os.path.getsize(full)
            if size > MAX_FILE or (not with_secrets and is_secret(name)):
                left_out.append(path)
            else:
                found.append((size, path, full))
    out, total = io.BytesIO(), 0
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as zipped, tarfile.open(fileobj=zipped, mode="w") as tar:
        for size, path, full in sorted(found):
            total += size
            if total > MAX_TOTAL:
                left_out.append(path)
                continue
            try:
                with open(full, "rb") as fh:
                    data = fh.read(MAX_FILE + 1)
                info = tarfile.TarInfo(path)
                info.mode = 0o755 if os.access(full, os.X_OK) else 0o644
                info.mtime = int(os.path.getmtime(full))
            except OSError:
                left_out.append(path)
                continue
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        note = json.dumps(sorted(left_out)).encode()
        info = tarfile.TarInfo(NOTE)
        info.size = len(note)
        tar.addfile(info, io.BytesIO(note))
    return out.getvalue(), sorted(left_out)


def entries(data):
    """Yields (path, mode, mtime, content) for each regular file."""
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar:
            if member.isfile():
                yield member.name, member.mode, member.mtime, tar.extractfile(member).read()


def digest(content):
    return hashlib.sha256(content).hexdigest()


def manifest(data):
    return {path: digest(content) for path, _, _, content in entries(data) if path != NOTE}


def _digest_of(full):
    try:
        with open(full, "rb") as fh:
            return digest(fh.read())
    except OSError:
        return None


def _spare_name(full, label):
    stem, ext = os.path.splitext(full)
    number, name = 1, "%s.%s%s" % (stem, label, ext)
    while os.path.lexists(name):
        number += 1
        name = "%s.%s-%d%s" % (stem, label, number, ext)
    return name


def _write(full, content, mode):
    os.makedirs(os.path.dirname(full), exist_ok=True)
    part = full + ".sagitra-part"
    with open(part, "wb") as fh:
        fh.write(content)
    os.chmod(part, 0o755 if mode & 0o100 else 0o644)
    os.replace(part, full)


def apply(root, data, last, mine_wins, refuse=()):
    """Bring `root` up to date with an archive.

    last: {path: digest} as of the previous copy, to tell "unchanged here" from
    "edited here". When a file was edited on both sides, `mine_wins` decides
    which version keeps the name; the other is saved next to it.
    """
    root = os.path.realpath(root)
    report = {"written": [], "both": [], "removed": [], "refused": []}
    incoming, left_out = set(), set()
    for path, mode, _, content in entries(data):
        if path == NOTE:
            left_out = set(json.loads(content))
            continue
        incoming.add(path)
        parts = path.split("/")
        full = os.path.join(root, *parts)
        inside = os.path.realpath(os.path.dirname(full)) + os.sep
        # The archive comes from another machine: it may not reach outside the
        # folder, into git's hooks, or over files we must not accept.
        if (path.startswith("/") or ".." in parts or not inside.startswith(root + os.sep)
                or os.path.islink(full) or {".git", *refuse} & {p.lower() for p in parts}):
            report["refused"].append(path)
            continue
        try:
            here = _digest_of(full)
            if here == digest(content):
                continue
            if here is None or here == last.get(path):
                _write(full, content, mode)
                report["written"].append(path)
            elif last.get(path) == digest(content):
                continue  # changed only here
            elif mine_wins:
                other = _spare_name(full, "cloud")
                _write(other, content, mode)
                report["both"].append(os.path.relpath(other, root))
            else:
                other = _spare_name(full, "cloud")
                os.replace(full, other)
                _write(full, content, mode)
                report["both"].append(os.path.relpath(other, root))
        except OSError:
            report["refused"].append(path)
    # Deleted on the other side since the last copy, and untouched here. An
    # empty archive is more likely a mistake than a wish to delete everything.
    for path in sorted(set(last) - incoming - left_out) if incoming else ():
        full = os.path.join(root, *path.split("/"))
        inside = os.path.realpath(os.path.dirname(full)) + os.sep
        if inside.startswith(root + os.sep) and not os.path.islink(full) and _digest_of(full) == last[path]:
            os.remove(full)
            report["removed"].append(path)
    return report
