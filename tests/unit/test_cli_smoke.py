from typer.testing import CliRunner

from pillole.cli import app


def test_help_prints() -> None:
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "pillole" in result.output.lower()


def _console_passes(name: str, level: int) -> bool:
    import logging

    handlers = [h for h in logging.getLogger().handlers if getattr(h, "_pillole_console", False)]
    assert len(handlers) == 1  # reconfigured, never stacked
    record = logging.LogRecord(name, level, __file__, 1, "msg", None, None)
    return handlers[0].level <= level and bool(handlers[0].filter(record))


def test_library_lines_reach_the_terminal_only_when_verbose() -> None:
    import logging

    CliRunner().invoke(app, ["status", "nessuno"])
    assert not _console_passes("httpx", logging.INFO)
    assert not _console_passes("google_genai.models", logging.INFO)
    assert _console_passes("httpx", logging.WARNING)
    assert _console_passes("pillole.dub.step", logging.INFO)
    assert not _console_passes("pillole.dub.step", logging.DEBUG)
    assert logging.getLogger().level == logging.DEBUG  # the run log file needs everything
    CliRunner().invoke(app, ["--verbose", "status", "nessuno"])
    assert _console_passes("httpx", logging.INFO)
    assert _console_passes("pillole.dub.step", logging.DEBUG)
