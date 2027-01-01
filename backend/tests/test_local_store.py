"""The local edition's file storage must behave like S3 to s3_store's callers."""
import pytest
from botocore.exceptions import ClientError

import app.services.s3_store as s3
from app.config import settings
from app.services.local_store import LocalStore

U, P = "user-1", "proj-1"


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "local_mode", True)
    monkeypatch.setattr(settings, "local_files_dir", tmp_path / "files")
    monkeypatch.setattr(s3, "_client", None)
    return s3.get_s3()


def names(tree):
    return {n["path"]: n["type"] for n in tree}


def test_local_mode_uses_the_disk(store, tmp_path):
    assert isinstance(store, LocalStore)
    s3.write_file(U, P, "main.tex", b"hi")
    assert (tmp_path / "files/objects/users/user-1/projects/proj-1/main.tex").read_bytes() == b"hi"


def test_read_write_delete(store):
    s3.write_file_text(U, P, "sections/intro.tex", "one\r\ntwo")
    assert s3.read_file_text(U, P, "sections/intro.tex") == "one\ntwo"
    s3.delete_file(U, P, "sections/intro.tex")
    with pytest.raises(FileNotFoundError):
        s3.read_file(U, P, "sections/intro.tex")
    assert s3.list_files(U, P) == []


def test_missing_objects_raise_the_codes_callers_check(store):
    with pytest.raises(ClientError) as e:
        s3.get_object_bytes("research/pdfs/none.pdf")
    assert e.value.response["Error"]["Code"] == "NoSuchKey"
    assert s3.head_etag(U, P, "none.tex") is None
    s3.delete_object("never/existed")
    with pytest.raises(FileNotFoundError):
        s3.rename_path(U, P, "none.tex", "other.tex")


def test_an_empty_folder_is_listed_and_a_similar_name_is_not_touched(store):
    s3.create_folder(U, P, "figures")
    s3.write_file(U, P, "figures-old/a.png", b"a")
    assert names(s3.list_files(U, P)) == {"figures": "folder", "figures-old": "folder"}
    s3.delete_file(U, P, "figures")
    assert names(s3.list_files(U, P)) == {"figures-old": "folder"}


def test_rename_folder_keeps_contents_and_empty_subfolders(store):
    s3.write_file(U, P, "a/x.tex", b"x")
    s3.create_folder(U, P, "a/empty")
    s3.rename_path(U, P, "a", "b/c")
    assert s3.read_file(U, P, "b/c/x.tex") == b"x"
    assert {k for k in (o["Key"] for o in store.list_objects_v2("", "")["Contents"])} == {
        f"users/{U}/projects/{P}/b/c/empty/", f"users/{U}/projects/{P}/b/c/x.tex"}


@pytest.mark.parametrize("path", [
    "../../../../../../escape.tex", "/abs.tex", "a//b.tex", "./x.tex", "100%.tex", "%folder", "%dotdot/x", "é ü.tex",
])
def test_odd_names_stay_inside_and_come_back_unchanged(store, tmp_path, path):
    s3.write_file(U, P, path, b"data")
    assert s3.read_file(U, P, path) == b"data"
    keys = [o["Key"] for o in store.list_objects_v2("", "")["Contents"]]
    assert keys == [f"users/{U}/projects/{P}/{path}"]
    outside = [p for p in tmp_path.rglob("*") if p.is_file() and not p.is_relative_to(tmp_path / "files/objects")]
    assert outside == []


def test_etag_matches_s3_and_follows_changes(store):
    s3.write_file(U, P, "main.tex", b"one")
    assert s3.head_etag(U, P, "main.tex") == s3._etag_for_bytes(b"one")
    s3.write_file(U, P, "main.tex", b"two")
    assert s3.head_etag(U, P, "main.tex") == s3._etag_for_bytes(b"two")


def test_sync_downloads_only_what_changed(store, tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    s3.write_file(U, P, "main.tex", b"one")
    s3.write_file(U, P, "figs/a.png", b"a")
    s3.sync_to_cache(U, P, str(cache))
    assert (cache / "figs/a.png").read_bytes() == b"a"
    (cache / "main.tex").write_bytes(b"untouched")  # same etag, so sync must leave it
    s3.delete_file(U, P, "figs/a.png")
    s3.sync_to_cache(U, P, str(cache))
    assert (cache / "main.tex").read_bytes() == b"untouched"
    assert not (cache / "figs/a.png").exists()


def test_a_name_cannot_be_both_file_and_folder(store):
    s3.write_file(U, P, "a", b"file")
    with pytest.raises(ClientError) as e:
        s3.write_file(U, P, "a/b", b"x")
    assert e.value.response["Error"]["Code"] == "KeyConflict"
    assert s3.read_file(U, P, "a") == b"file"
    s3.delete_file(U, P, "a")
    s3.write_file(U, P, "a/b", b"x")  # free again
