from typer.testing import CliRunner

from pillole.cli import app


def test_help_prints() -> None:
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "pillole" in result.output.lower()


def test_library_loggers_are_quiet_unless_verbose() -> None:
    import logging

    from pillole.cli import NOISY_LOGGERS

    CliRunner().invoke(app, ["status", "nessuno"])
    assert all(logging.getLogger(n).level == logging.WARNING for n in NOISY_LOGGERS)
    CliRunner().invoke(app, ["--verbose", "status", "nessuno"])
    assert all(logging.getLogger(n).level == logging.INFO for n in NOISY_LOGGERS)
