from pathlib import Path

from pillole.blur.detect import Detection
from pillole.blur.manifest import Manifest, ManifestItem, TrackPoint, iou, merge, same_item
from pillole.blur.track import track

KW = {"pad_seconds": 0.5, "pad_pixels": 6, "width": 1280, "height": 720, "duration": 60.0}


def _det(t: float, y: int, text: str = "mario.rossi@example.com", x: int = 100) -> Detection:
    return Detection(t, "email", text, (x, y, x + 200, y + 20))


def test_static_item_spans_until_the_next_analysed_frame() -> None:
    times = [0.0, 30.0, 45.0]
    items = track([_det(0.0, 100), _det(30.0, 100)], times, **KW)
    assert len(items) == 1
    item = items[0]
    assert (item.start, item.end) == (0.0, 45.0)  # seen at 0 and 30, gone at the frame at 45
    assert item.track[0].box == (94, 94, 306, 126)  # padded by 6 px
    assert item.origin == "auto" and item.enabled


def test_scroll_is_one_track_and_duplicates_in_a_frame_are_two() -> None:
    times = [round(k / 10, 1) for k in range(20)]
    scroll = [_det(t, 400 - 12 * k) for k, t in enumerate(times)]
    other = [_det(t, 650, x=700) for t in times]  # same email elsewhere on screen
    items = track(scroll + other, times, **KW)
    assert len(items) == 2
    assert sorted(len(i.track) for i in items) == [20, 20]


def test_long_gap_splits_the_item() -> None:
    times = [float(k) for k in range(10)]
    items = track([_det(0.0, 100), _det(1.0, 100), _det(8.0, 100)], times, **KW)
    assert len(items) == 2


def _item(item_id: str, start: float, end: float, *, origin: str = "auto", enabled: bool = True,
          text: str = "Mario Rossi", y: int = 100) -> ManifestItem:  # fmt: skip
    return ManifestItem(id=item_id, origin=origin, category="person_name", text=text,  # type: ignore[arg-type]
                        track=[TrackPoint(t=start, box=(100, y, 300, y + 20))],
                        start=start, end=end, enabled=enabled)  # fmt: skip


def test_box_at_holds_when_static_and_unions_in_motion() -> None:
    item = ManifestItem(id="B0001", origin="auto", category="email", text="x", start=0, end=10,
                        track=[TrackPoint(t=0.0, box=(0, 100, 50, 120)),
                               TrackPoint(t=5.0, box=(0, 100, 50, 120)),
                               TrackPoint(t=5.1, box=(0, 80, 50, 100)),
                               TrackPoint(t=9.0, box=(0, 60, 50, 80))])  # fmt: skip
    assert item.box_at(2.0, 0.1) == (0, 100, 50, 120)
    assert item.box_at(5.05, 0.1) == (0, 80, 50, 120)  # union during the scroll step
    assert item.box_at(7.0, 0.1) == (0, 80, 50, 100)  # static again: holds
    assert item.box_at(20.0, 0.1) == (0, 60, 50, 80)
    assert item.active(0.0) and not item.active(10.0)


def test_iou_and_same_item() -> None:
    assert iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1.0
    assert iou((0, 0, 10, 10), (20, 20, 30, 30)) == 0.0
    assert same_item(_item("a", 0, 5), _item("b", 4, 9))
    assert not same_item(_item("a", 0, 5), _item("b", 6, 9))
    assert not same_item(_item("a", 0, 5), _item("b", 0, 5, text="Luca Bianchi"))
    assert not same_item(_item("a", 0, 5), _item("b", 0, 5, y=400))


def test_merge_keeps_manual_decisions_and_never_reuses_ids(tmp_path: Path) -> None:
    first = merge(None, [_item("", 0, 5), _item("", 10, 15, text="Luca Bianchi"),
                         _item("", 20, 25, text="Sara Neri")])  # fmt: skip
    assert [i.id for i in first.items] == ["B0001", "B0002", "B0003"] and first.next_id == 4
    first.get("b0002").enabled = False  # type: ignore[union-attr]  # user: `blur remove B0002`
    first.items.append(_item(first.new_id(), 30, 35, origin="manual_box", text=""))  # B0004
    first.save(tmp_path / "m.json")

    old = Manifest.load(tmp_path / "m.json")
    again = merge(old, [_item("", 0.2, 5), _item("", 10, 15, text="Luca Bianchi"),
                        _item("", 40, 45, text="Paolo Verdi")])  # fmt: skip
    by_id = {i.id: i for i in again.items}
    assert by_id["B0001"].enabled  # same detection keeps its ID
    assert not by_id["B0002"].enabled  # disabled by hand: stays disabled, not duplicated
    assert by_id["B0004"].origin == "manual_box"  # manual entries survive
    assert "B0003" not in by_id  # auto item no longer detected is dropped
    assert by_id["B0005"].text == "Paolo Verdi"  # new item: fresh ID, 3 is not reused
    assert again.next_id == 6
    assert sum(i.text == "Luca Bianchi" for i in again.items) == 1


def test_padding_stops_at_screen_changes() -> None:
    # static before and after: appeared within one decode step of 20.0, gone at 30.0
    items = track([_det(20.0, 100)], [10.0, 20.0, 30.0], **KW)
    assert (items[0].start, items[0].end) == (19.9, 30.0)
    # in motion: one more analysed frame on each side (OCR misses lines at the viewport edge)
    times = [10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 20.0]
    items = track([_det(10.2, 100), _det(10.3, 100)], times, **KW)
    assert (items[0].start, items[0].end) == (10.0, 10.5)
    # first analysed frame of the video: the full pad applies before it
    lone = track([_det(0.4, 100)], [0.4, 9.0], **KW)
    assert (lone[0].start, lone[0].end) == (0.0, 9.0)


def test_sliding_notification_stays_one_item() -> None:
    times = [30.0, 30.4, 30.6, 30.8, 33.0]
    slide = [_det(30.4, 524, x=1091), _det(30.6, 524, x=970), _det(30.8, 524, x=968)]
    assert len(track(slide, times, **KW)) == 1


def test_report_snapshot_prefers_the_stable_point() -> None:
    from pillole.blur.report import snapshot_point

    item = ManifestItem(id="B0001", origin="auto", category="email", text="x", start=30.3,
                        end=34.1, track=[TrackPoint(t=30.4, box=(1091, 0, 1200, 20)),
                                         TrackPoint(t=30.6, box=(970, 0, 1100, 20)),
                                         TrackPoint(t=33.3, box=(968, 0, 1100, 20))])  # fmt: skip
    assert snapshot_point(item).t == 30.6  # 30.6 → 33.3 is the longest stretch on screen
