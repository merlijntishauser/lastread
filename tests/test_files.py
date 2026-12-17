"""One way to replace a file (engine/files.py), and nobody with a way of their own."""

import os
import pathlib
import stat

import pytest

from lastread.engine import files

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "lastread"


def test_a_file_is_replaced_whole_and_is_its_owners_alone(tmp_path):
    path = tmp_path / "kept.json"
    path.write_text("old")
    path.chmod(0o644)
    files.replace(str(path), "né\n")
    assert path.read_bytes() == "né\n".encode() and stat.S_IMODE(path.stat().st_mode) == 0o600
    files.replace(str(path), b"\x89PNG")
    assert path.read_bytes() == b"\x89PNG" and os.listdir(tmp_path) == ["kept.json"]


def test_a_write_that_fails_leaves_the_old_file_and_nothing_beside_it(tmp_path, monkeypatch):
    path = tmp_path / "kept.json"
    path.write_text("old")

    def full(a, b):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", full)
    with pytest.raises(OSError, match="No space left"):
        files.replace(str(path), "new")
    assert path.read_text() == "old" and os.listdir(tmp_path) == ["kept.json"]
    with pytest.raises(FileNotFoundError):
        files.replace(str(tmp_path / "nowhere" / "kept.json"), "new")


def test_every_file_is_replaced_that_one_way():
    own = [str(p.relative_to(SRC)) for p in SRC.rglob("*.py") if "os.replace(" in p.read_text()]
    assert own == ["engine/files.py"]
