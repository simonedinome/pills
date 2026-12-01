import pytest

from pillole.core.timeparse import TimeFormatError, format_duration, parse_time


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("842.5", 842.5), ("0", 0), ("14:02", 842), ("14:02.5", 842.5), ("1:00:00", 3600),
     ("01:02:03", 3723), (" 7 ", 7)],
)  # fmt: skip
def test_parse_time(text: str, seconds: float) -> None:
    assert parse_time(text) == pytest.approx(seconds)


@pytest.mark.parametrize("text", ["", "abc", "1:2:3:4", "-5", "10:75", "1.5:00", "1:-1"])
def test_parse_time_rejects(text: str) -> None:
    with pytest.raises(TimeFormatError):
        parse_time(text)


def test_format_duration() -> None:
    assert format_duration(None) == "-"
    assert format_duration(65.4) == "1:05"
    assert format_duration(3723) == "1:02:03"
