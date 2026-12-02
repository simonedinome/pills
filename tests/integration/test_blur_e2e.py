"""Blur end to end on the synthetic webinar: real OCR, `fake` classifier for names/addresses."""

import json
import re
from typing import Any

import pytest
from make_fixture_video import make_fixture

from pillole import Pipeline, Settings
from pillole.blur.manifest import Manifest

PII = {"person_name", "email", "booking_number", "rewards_number", "phone", "card_number",
       "address"}  # fmt: skip
KEEP = {"presenter", "hotel_name", "price"}


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text.lower())


@pytest.fixture(scope="module")
def blur_run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("blur")
    fx = make_fixture(root / "fx", duration=60, fps=10)
    truth = json.loads(fx["ground_truth"].read_text())
    terms: dict[str, list[str]] = {"person_name": [], "address": []}
    for item in truth["items"]:
        if item["category"] == "person_name":
            terms["person_name"].append(item["text"].removeprefix("Ospite: "))
        if item["category"] == "address":
            terms["address"].append(item["text"])
    settings = Settings.load(overrides={
        "providers": {"stt": "fake", "llm": "fake", "pii": "fake"},
        "fake": {"transcript": str(fx["stt"]), "pii_terms": terms},
        "languages": ["it"],
    })  # fmt: skip
    pipeline = Pipeline(settings, work_root=root / "work", output_root=root / "output")
    outcome = pipeline.run(fx["video"], "fx", presenter=truth["presenter"], until="blur_detect")
    manifest = Manifest.load(pipeline.workspace("fx").blur_manifest)
    return {"truth": truth, "manifest": manifest, "outcome": outcome, "pipeline": pipeline}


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
