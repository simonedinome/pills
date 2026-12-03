"""Blur end to end on the synthetic webinar: real OCR, `fake` classifier for names/addresses."""

import json
import re
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest
from make_fixture_video import make_fixture

from pillole import Pipeline, Settings
from pillole.blur.manifest import Manifest
from pillole.core.protocols import Transcription, Word
from pillole.render.blur_apply import FILL
from pillole.render.export import Metadata
from pillole.transcribe.normalize import build_transcript

PII = {"person_name", "email", "booking_number", "rewards_number", "phone", "card_number",
       "address"}  # fmt: skip
KEEP = {"presenter", "hotel_name", "price"}


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text.lower())


@pytest.fixture(scope="module")
def blur_run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return build_blur_run(tmp_path_factory.mktemp("blur"))


def build_blur_run(root: Path) -> dict[str, Any]:
    fx = make_fixture(root / "fx", duration=60, fps=10)
    truth = json.loads(fx["ground_truth"].read_text())
    terms: dict[str, list[str]] = {"person_name": [], "address": []}
    for item in truth["items"]:
        if item["category"] == "person_name":
            terms["person_name"].append(item["text"].removeprefix("Ospite: "))
        if item["category"] == "address":
            terms["address"].append(item["text"])
    words = json.loads(fx["stt"].read_text())
    n = len(build_transcript(Transcription(
        provider="fake", language="it", duration=words["duration"],
        words=[Word.model_validate(w) for w in words["words"]])).sentences)  # fmt: skip
    one_pill = {"segments": [{
        "start_sentence_id": 0, "end_sentence_id": n - 1, "type": "tutorial",
        "title_it": "Gestionale", "title_en": "PMS", "description_it": "Demo.",
        "description_en": "Demo.", "tags_it": ["a", "b", "c"], "tags_en": ["a", "b", "c"],
    }]}  # fmt: skip
    (root / "llm.json").write_text(json.dumps([one_pill]))
    settings = Settings.load(overrides={
        "providers": {"stt": "fake", "llm": "fake", "pii": "fake"},
        "fake": {"transcript": str(fx["stt"]), "pii_terms": terms,
                 "llm_responses": str(root / "llm.json")},
        "languages": ["it"], "segment": {"min_seconds": 20},
        "render": {"preset": "ultrafast", "crf": 18},
    })  # fmt: skip
    pipeline = Pipeline(settings, work_root=root / "work", output_root=root / "output")
    outcome = pipeline.run(fx["video"], "fx", presenter=truth["presenter"], until="render")
    manifest = Manifest.load(pipeline.workspace("fx").blur_manifest)
    return {"truth": truth, "manifest": manifest, "outcome": outcome, "pipeline": pipeline,
            "root": root}  # fmt: skip


def test_every_pii_item_is_in_the_manifest(blur_run: dict[str, Any]) -> None:
    found = {_norm(i.text) for i in blur_run["manifest"].items}

    def covered(text: str) -> bool:
        return any(f and (f in _norm(text) or _norm(text) in f) for f in found)

    truth = blur_run["truth"]["items"]
    missing = [i["id"] for i in truth if i["category"] in PII and not covered(i["text"])]
    assert missing == []


def test_keep_items_are_never_in_the_manifest(blur_run: dict[str, Any]) -> None:
    keep = {_norm(i["text"]) for i in blur_run["truth"]["items"] if i["category"] in KEEP}
    flagged = [i.text for i in blur_run["manifest"].items if _norm(i.text) in keep]
    assert flagged == []
    assert not any("annabianchi" in _norm(i.text) for i in blur_run["manifest"].items)


def test_detect_rerun_keeps_manual_decisions(blur_run: dict[str, Any]) -> None:
    pipeline, ws = blur_run["pipeline"], blur_run["pipeline"].workspace("fx")
    manifest = Manifest.load(ws.blur_manifest)
    target = manifest.items[0]
    target.enabled = False
    manifest.save(ws.blur_manifest)
    pipeline.run(None, "fx", until="blur_detect", force=["blur_detect"])
    again = Manifest.load(ws.blur_manifest)
    assert not again.get(target.id).enabled  # type: ignore[union-attr]
    assert len(again.items) == len(manifest.items)


def _rendered_frames(video: Path) -> list[np.ndarray]:
    cap = cv2.VideoCapture(str(video))
    frames = []
    while True:
        ok, img = cap.read()
        if not ok:
            return frames
        frames.append(img)


def _filled(frame: np.ndarray, box: list[float]) -> float:
    x1, y1, x2, y2 = (int(v) for v in box)
    region = frame[y1:y2, x1:x2].astype(int)
    if region.size == 0:
        return 1.0
    close = (np.abs(region - np.array(FILL)) <= 15).all(axis=2)
    return float(close.mean())


def _coverage(blur_run: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(PII frames left readable, keep-visible frames covered) in the rendered pill."""
    out = blur_run["root"] / "output" / "fx"
    meta = Metadata.load(out / "metadata.json").pillole[0]
    frames = _rendered_frames(out / meta.file)
    fps = blur_run["truth"]["fps"]
    leaks, hidden = [], []
    for item in blur_run["truth"]["items"]:
        full = max(f[4] - f[2] for f in item["frames"])
        for t, *box in item["frames"]:
            k = round((t - meta.source_start) * fps)
            if not 0 <= k < len(frames) or box[3] - box[1] < 0.7 * full:
                continue  # outside the pill, or cut by the viewport edge: not readable
            filled = _filled(frames[k], box)
            if item["category"] in PII and filled < 0.9:
                leaks.append(f"{item['id']}@{t}")
            if item["category"] in KEEP and filled > 0.5:
                hidden.append(f"{item['id']}@{t}")
    return leaks, hidden


def test_rendered_pill_hides_every_pii_box_and_keeps_the_rest(blur_run: dict[str, Any]) -> None:
    """SPEC-blur criteria 1-2. A keep-visible item may be covered for at most one 10 fps frame
    right before a screen change: boxes start one decode step early so nothing leaks."""
    leaks, hidden = _coverage(blur_run)
    assert leaks == []
    per_item: dict[str, int] = {}
    for h in hidden:
        per_item[h.split("@")[0]] = per_item.get(h.split("@")[0], 0) + 1
    assert all(n <= 1 for n in per_item.values()), hidden


def test_report_shows_each_item_as_it_appears_in_the_pill(blur_run: dict[str, Any]) -> None:
    import base64

    from pillole.blur.report import write_report

    ws = blur_run["pipeline"].workspace("fx")
    write_report(ws.blur_report, "fx", blur_run["root"] / "fx" / "video.mp4",
                 Manifest.load(ws.blur_manifest), None, ws.blur_leakcheck,
                 blur_run["root"] / "output" / "fx")  # fmt: skip
    page = ws.blur_report.read_text()
    after = re.findall(r'alt="(B\d+) nella pillola" src="data:image/jpeg;base64,([^"]+)"', page)
    assert len(after) == len(Manifest.load(ws.blur_manifest).items)
    covered = 0
    for _, b64 in after:
        img = cv2.imdecode(np.frombuffer(base64.b64decode(b64), np.uint8), cv2.IMREAD_COLOR)
        covered += bool((np.abs(img.astype(int) - np.array(FILL)) <= 15).all(axis=2).any())
    assert covered == len(after)  # every "after" crop shows the solid blur box


def test_removed_item_is_visible_again_after_render(blur_run: dict[str, Any]) -> None:
    """SPEC-blur criterion 3: `blur remove` reaches the next render."""
    pipeline, ws = blur_run["pipeline"], blur_run["pipeline"].workspace("fx")
    manifest = Manifest.load(ws.blur_manifest)
    card = next(i for i in manifest.items if i.category == "card_number")
    card.enabled = False
    manifest.save(ws.blur_manifest)
    outcome = pipeline.run(None, "fx", until="render")
    assert "render" in outcome.executed  # manifest changed → render is stale
    out = blur_run["root"] / "output" / "fx"
    meta = Metadata.load(out / "metadata.json").pillole[0]
    frames = _rendered_frames(out / meta.file)
    point = card.track[0]
    k = round((point.t - meta.source_start) * blur_run["truth"]["fps"])
    assert _filled(frames[k], list(point.box)) < 0.5


def test_leak_check_passes_and_accepts_items_removed_by_hand(blur_run: dict[str, Any]) -> None:
    """SPEC-blur criterion 1 via the leak check, and project criterion 4 (`run` exits 0)."""
    from pillole.blur.leakcheck import LeakReport

    pipeline, ws = blur_run["pipeline"], blur_run["pipeline"].workspace("fx")
    outcome = pipeline.run(None, "fx")
    assert outcome.stopped_at is None and "blur_check" in outcome.executed
    report = LeakReport.load(ws.blur_leakcheck)
    assert report.leaks == []
    # the card disabled by the previous test is readable again, but accepted, not a failure
    assert any(leak.category == "card_number" for leak in report.accepted)
    page = ws.blur_report.read_text()
    assert "Leak check: nessun dato personale leggibile" in page


def test_leak_check_fails_the_run_on_a_real_leak(blur_run: dict[str, Any]) -> None:
    from pillole.core.steps import StepFailed

    pipeline, ws = blur_run["pipeline"], blur_run["pipeline"].workspace("fx")
    manifest = Manifest.load(ws.blur_manifest)
    manifest.items = [i for i in manifest.items if i.category != "email"]  # simulate a miss
    manifest.save(ws.blur_manifest)
    with pytest.raises(StepFailed, match="ancora leggibili"):
        pipeline.run(None, "fx")
    assert "Leak check:" in ws.blur_report.read_text()
