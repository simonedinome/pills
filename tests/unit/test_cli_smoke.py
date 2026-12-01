from typer.testing import CliRunner

from pillole.cli import app


def test_help_prints() -> None:
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "pillole" in result.output.lower()
