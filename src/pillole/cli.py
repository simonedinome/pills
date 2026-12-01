"""Command-line interface. Messages are in Italian; logic lives in Pipeline."""

import typer

app = typer.Typer(help="Trasforma un webinar registrato in pillole IT/EN.", no_args_is_help=True)


@app.callback()
def main() -> None:
    """Pillole: webinar → pillole video."""
