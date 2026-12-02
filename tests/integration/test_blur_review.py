"""T20: blur list/add/remove/restore/report on a hand-built workspace (no OCR run needed)."""

import base64
import re
from pathlib import Path

import cv2
import numpy as np
import pytest
from typer.testing import CliRunner

from pillole.blur.manifest import Manifest, ManifestItem, TrackPoint
from pillole.blur.ocr import OcrFrame, OcrLine, write_cache
from pillole.blur.review import match_span
from pillole.cli import app
from pillole.core.probe import probe
from pillole.core.state import State
from pillole.core.workspace import Workspace

runner = CliRunner()


@pytest.fixture
def ws(tmp_path: Path, sample_video: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.chdir(tmp_path)
    ws = Workspace(Path("work"), "w1").ensure()
    probe(sample_video).save(ws.source)
    State(webinar_id="w1").save(ws.state)
    frames = [
        OcrFrame(t=t, lines=[OcrLine(text="Ospite: Mario Rossi", box=(10, 10, 200, 30)),
                             OcrLine(text="Hotel Duomo", box=(10, 50, 120, 70))])
        for t in (0.0, 1.0, 2.0)
    ]  # fmt: skip
    write_cache(ws.blur_ocr, "rapidocr", iter(frames))
    m = Manifest()
    m.items.append(ManifestItem(id=m.new_id(), origin="auto", category="email", text="a@b.it",
                                track=[TrackPoint(t=0.5, box=(5, 5, 60, 20))], start=0.0,
                                end=1.5))  # fmt: skip
    m.save(ws.blur_manifest)
    return ws


def _manifest(ws: Workspace) -> Manifest:
    return Manifest.load(ws.blur_manifest)


def test_match_span() -> None:
    assert match_span("mario rossi", "Ospite: Mario Rossi") == (8, 19)
    assert match_span("Mario Rosi", "Ospite: Mario Rossi") is not None  # fuzzy (OCR typo)
    assert match_span("Luca Bianchi", "Ospite: Mario Rossi") is None


def test_remove_restore_never_delete(ws: Workspace) -> None:
    assert runner.invoke(app, ["blur", "remove", "w1", "b0001"]).exit_code == 0
    assert not _manifest(ws).items[0].enabled and len(_manifest(ws).items) == 1
    listed = runner.invoke(app, ["blur", "list", "w1"]).output
    assert "✗ B0001" in listed
    assert runner.invoke(app, ["blur", "restore", "w1", "B0001"]).exit_code == 0
    assert _manifest(ws).items[0].enabled
    bad = runner.invoke(app, ["blur", "remove", "w1", "B0099"])
    assert bad.exit_code == 1 and "B0099" in bad.output


def test_add_text_uses_saved_ocr(ws: Workspace) -> None:
    result = runner.invoke(app, ["blur", "add", "w1", "--text", "Mario Rossi", "--to", "1.5"])
    assert result.exit_code == 0, result.output
    added = [i for i in _manifest(ws).items if i.origin == "manual_text"]
    assert len(added) == 1 and added[0].id == "B0002"
    assert [p.t for p in added[0].track] == [0.0, 1.0]  # limited by --to
    x1, _, x2, _ = added[0].track[0].box
    assert x1 > 10 + 6 and x2 <= 200 + 6  # the name only (plus pad_pixels), not "Ospite:"
    missing = runner.invoke(app, ["blur", "add", "w1", "--text", "Luca Bianchi"])
    assert missing.exit_code == 1 and "non trovato" in missing.output


def test_add_box_and_validation(ws: Workspace) -> None:
    ok = runner.invoke(app, ["blur", "add", "w1", "--box", "0,0,100,50", "--from", "0:01",
                             "--to", "2"])  # fmt: skip
    assert ok.exit_code == 0, ok.output
    item = _manifest(ws).get("B0002")
    assert item is not None and item.origin == "manual_box" and (item.start, item.end) == (1, 2)
    outside = runner.invoke(app, ["blur", "add", "w1", "--box", "0,0,9999,50", "--from", "0",
                                  "--to", "1"])  # fmt: skip
    assert outside.exit_code == 1 and "esce dal video" in outside.output


def _images(page: str) -> list[np.ndarray]:
    return [cv2.imdecode(np.frombuffer(base64.b64decode(b), np.uint8), cv2.IMREAD_COLOR)
            for b in re.findall(r"data:image/jpeg;base64,([A-Za-z0-9+/=]+)", page)]  # fmt: skip


def test_report_is_self_contained_and_stays_in_work(ws: Workspace) -> None:
    result = runner.invoke(app, ["blur", "report", "w1"])
    assert result.exit_code == 0, result.output
    page = ws.blur_report.read_text()
    assert "B0001" in page and "a@b.it" in page and "mostra schermata intera" in page
    zoom, context = _images(page)
    assert zoom.shape[1] == 320  # crop at native resolution: the 320×240 source is not shrunk
    assert context.shape[:2] == (240, 320)  # small source: the context keeps its size
    assert "Pillole non ancora renderizzate" in page  # no "as in the pill" image yet
    assert "Leak check non ancora eseguito" in page
    assert ws.blur_report.parent == ws.blur_dir


def test_commands_need_a_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["blur", "list", "w9"])
    assert result.exit_code == 1 and "blur detect" in result.output
