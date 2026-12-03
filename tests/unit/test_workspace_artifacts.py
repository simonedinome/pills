import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import ClassVar

import pytest

from pillole.core.artifacts import (
    Artifact,
    ArtifactError,
    atomic_write_bytes,
    atomic_write_json,
)
from pillole.core.workspace import Workspace, WorkspaceError


class Sample(Artifact):
    SCHEMA_VERSION: ClassVar[int] = 2
    name: str


@pytest.mark.parametrize("bad", ["", "../x", "a/b", ".hidden", "a" * 101, "a..b"])
def test_invalid_webinar_id(tmp_path: Path, bad: str) -> None:
    with pytest.raises(WorkspaceError):
        Workspace(tmp_path, bad)


def test_layout_and_ensure_removes_stale_temp_files(tmp_path: Path) -> None:
    ws = Workspace(tmp_path, "ota-2026-11")
    assert not ws.exists()
    ws.ensure()
    assert ws.exists() and ws.blur_frames.is_dir() and ws.dub_clips.is_dir()
    assert ws.blur_manifest == tmp_path / "ota-2026-11" / "blur" / "manifest.json"
    stale = ws.dir / ".state.json.abc.tmp"
    stale.write_text("partial")
    ws.ensure()
    assert not stale.exists()


def test_atomic_write_replaces_content(tmp_path: Path) -> None:
    target = tmp_path / "sub" / "a.json"
    atomic_write_json(target, {"x": "è"})
    atomic_write_json(target, {"x": 2})
    assert json.loads(target.read_text()) == {"x": 2}
    assert list(target.parent.iterdir()) == [target]


def test_failed_write_keeps_old_content_and_no_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "a.txt"
    atomic_write_bytes(target, b"old")

    def boom(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        atomic_write_bytes(target, b"new")
    assert target.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [target]


_CHILD = """
import os, sys, time
from pathlib import Path
from pillole.core.artifacts import atomic_write_bytes
marker = Path(sys.argv[2])
def hang(fd):
    marker.write_text("in fsync")
    time.sleep(60)
os.fsync = hang
atomic_write_bytes(Path(sys.argv[1]), b"new" * 1_000_000)
"""


def test_killed_write_never_leaves_partial_file(tmp_path: Path) -> None:
    target = tmp_path / "artifact.json"
    target.write_bytes(b"old")
    marker = tmp_path / "marker"
    proc = subprocess.Popen([sys.executable, "-c", _CHILD, str(target), str(marker)])
    deadline = time.monotonic() + 20
    while not marker.exists():
        assert time.monotonic() < deadline, "child never reached fsync"
        time.sleep(0.05)
    proc.send_signal(signal.SIGKILL)
    proc.wait()
    assert target.read_bytes() == b"old"


def test_artifact_roundtrip_and_version_stamp(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    Sample(name="x").save(path)
    assert json.loads(path.read_text())["schema_version"] == 2
    assert Sample.load(path).name == "x"


def test_artifact_rejects_other_version(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"schema_version": 1, "name": "x"}))
    with pytest.raises(ArtifactError, match="schema_version 1"):
        Sample.load(path)


def test_artifact_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ArtifactError, match="mancante"):
        Sample.load(tmp_path / "nope.json")
