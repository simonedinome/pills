import numpy as np
import pytest

from pillole.blur.manifest import Manifest, ManifestItem, TrackPoint
from pillole.render.blur_apply import FILL, make_filter


def _manifest(enabled: bool = True) -> Manifest:
    m = Manifest()
    m.items.append(ManifestItem(id=m.new_id(), origin="auto", category="email", text="x",
                                track=[TrackPoint(t=1.0, box=(10, 10, 50, 30))], start=1.0,
                                end=2.0, enabled=enabled))  # fmt: skip
    return m


def _frame() -> np.ndarray:
    rng = np.random.default_rng(1)
    return rng.integers(0, 255, (60, 100, 3), dtype=np.uint8)


@pytest.mark.parametrize("style", ["solid", "pixelate", "gaussian"])
def test_styles_change_only_the_box_and_only_while_active(style: str) -> None:
    apply = make_filter(_manifest(), style, 10, (100, 60), (100, 60))
    assert apply is not None
    before = _frame()
    inside = apply(before.copy(), 1.5)
    assert not np.array_equal(inside[10:30, 10:50], before[10:30, 10:50])
    mask = np.ones(before.shape[:2], bool)
    mask[10:30, 10:50] = False
    assert np.array_equal(inside[mask], before[mask])
    assert np.array_equal(apply(before.copy(), 2.0), before)  # end is exclusive
    assert np.array_equal(apply(before.copy(), 0.5), before)
    if style == "solid":
        assert (inside[10:30, 10:50] == FILL).all()


def test_disabled_items_mean_no_filter_and_boxes_scale() -> None:
    assert make_filter(_manifest(enabled=False), "solid", 10, (100, 60), (100, 60)) is None
    apply = make_filter(_manifest(), "solid", 10, (100, 60), (50, 30))
    assert apply is not None
    out = apply(np.zeros((30, 50, 3), np.uint8) + 255, 1.5)
    assert (out[5:15, 5:25] == FILL).all() and (out[20:, :] == 255).all()


def test_report_zoom_window_keeps_native_pixels_and_stays_in_frame() -> None:
    from pillole.blur.report import _zoom_window

    assert _zoom_window((600, 300, 700, 330), 1280, 720) == (410, 235, 890, 395)  # 480 px min
    left, top, right, bottom = _zoom_window((1200, 700, 1270, 718), 1280, 720)
    assert right == 1280 and bottom == 720 and right - left == 480 and bottom - top == 160
