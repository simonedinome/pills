"""Command-line interface. Messages are in Italian; all logic lives in Pipeline."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer

from pillole.blur.commands import BlurError, BlurReview
from pillole.core import progress
from pillole.core.artifacts import ArtifactError
from pillole.core.config import ConfigError, Settings
from pillole.core.estimate import table
from pillole.core.probe import ProbeError
from pillole.core.state import utcnow
from pillole.core.steps import DagError, StepFailed
from pillole.core.timeparse import TimeFormatError, format_duration, parse_time
from pillole.core.workspace import WorkspaceError
from pillole.dub.voices import DEFAULT_VOICES, compare_voices, sample_text
from pillole.pipeline import STEP_NAMES, Pipeline, PipelineError, RunOutcome

EXIT_FAILED = 1
EXIT_STOPPED = 3

STATUS_LABELS = {
    "pending": "da fare",
    "running": "interrotto",
    "done": "completato",
    "failed": "fallito",
    "skipped": "saltato",
}

app = typer.Typer(help="Trasforma un webinar registrato in pillole IT/EN.", no_args_is_help=True)
blur_app = typer.Typer(help="Rilevamento e revisione dei dati personali a schermo.")
app.add_typer(blur_app, name="blur")

ConfigOpt = Annotated[
    Path | None, typer.Option("--config", help="File YAML di configurazione (default config.yaml).")
]
IdArg = Annotated[str, typer.Argument(help="Identificativo del webinar.")]
ForceOpt = Annotated[bool, typer.Option("--force", help="Rifà lo step anche se già completato.")]


def _time(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return parse_time(value)
    except TimeFormatError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _box(value: str | None) -> str | None:
    if value is None:
        return None
    parts = value.split(",")
    if len(parts) != 4 or not all(p.strip().isdigit() for p in parts):
        raise typer.BadParameter("usa --box x1,y1,x2,y2 (pixel interi)")
    x1, y1, x2, y2 = (int(p) for p in parts)
    if x2 <= x1 or y2 <= y1:
        raise typer.BadParameter("il riquadro deve avere x2 > x1 e y2 > y1")
    return value


TIME_HELP = "Tempo: secondi, mm:ss, hh:mm:ss"
TimeOpt = Annotated[str | None, typer.Option(callback=_time, help=TIME_HELP)]


def _fail(message: str, code: int = EXIT_FAILED) -> NoReturn:
    typer.secho(message, fg=typer.colors.RED, err=True)
    raise typer.Exit(code)


def _merge(base: dict[str, Any], top: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in top.items():
        nested = isinstance(value, dict) and isinstance(out.get(key), dict)
        out[key] = _merge(out[key], value) if nested else value
    return out


def _pipeline(
    config: Path | None, webinar_id: str, overrides: dict[str, Any] | None = None
) -> Pipeline:
    """Settings = config + env + this webinar's saved run flags + the flags of this command."""
    try:
        stored = Pipeline(Settings.load(config)).stored_overrides(webinar_id)
        merged = _merge(stored, overrides or {})
        command = shlex.join(["pillole", *sys.argv[1:]])
        return Pipeline(Settings.load(config, merged), cli_overrides=merged, command=command,
                        progress=progress.reporter())  # fmt: skip
    except (ConfigError, WorkspaceError, ArtifactError) as exc:
        _fail(str(exc))


def _overrides(blur: bool | None, langs: str | None) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    if blur is not None:
        overrides["blur"] = {"enabled": blur}
    if langs:
        overrides["languages"] = [x.strip() for x in langs.split(",") if x.strip()]
    return overrides


def _report(outcome: RunOutcome) -> None:
    if outcome.executed:
        typer.echo(f"Step eseguiti: {', '.join(outcome.executed)}")
    if outcome.stopped_at:
        _fail(
            f"Pipeline interrotta: lo step '{outcome.stopped_at}' non è ancora implementato. "
            "Gli step precedenti sono salvati.",
            EXIT_STOPPED,
        )
    if not outcome.executed:
        typer.echo("Niente da fare: tutti gli step sono già completati.")


def _run_step(
    webinar_id: str, step: str, force: bool, config: Path | None, video: Path | None = None
) -> None:
    pipeline = _pipeline(config, webinar_id)
    try:
        outcome = pipeline.run(video, webinar_id, until=step, force=[step] if force else ())
    except (PipelineError, WorkspaceError, StepFailed, DagError) as exc:
        _fail(str(exc))
    _report(outcome)


@app.callback()
def main(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Log dettagliati.")] = False,
) -> None:
    """Pillole: webinar → pillole video."""
    progress.setup_terminal(verbose)


@app.command()
def run(
    video: Annotated[Path, typer.Argument(help="Video del webinar (mp4).")],
    webinar_id: Annotated[str, typer.Option("--webinar-id", help="Identificativo del webinar.")],
    presenter: Annotated[
        str | None, typer.Option(help="Nome del relatore (resta visibile).")
    ] = None,
    category: Annotated[
        str | None, typer.Option(help="Categoria Learning Lab di tutte le pillole.")
    ] = None,
    blur: Annotated[
        bool | None,
        typer.Option(
            "--blur/--no-blur", help="Attiva/salta il blur (default: config o ultimo run)."
        ),
    ] = None,
    langs: Annotated[str | None, typer.Option(help="Lingue, es. it,en")] = None,
    from_step: Annotated[
        str | None, typer.Option("--from-step", help=f"Rifà da: {', '.join(STEP_NAMES)}")
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Rifà tutti gli step.")] = False,
    config: ConfigOpt = None,
) -> None:
    """Esegue (o riprende) l'intera pipeline."""
    overrides = _overrides(blur, langs)
    if from_step is not None and from_step not in STEP_NAMES:
        raise typer.BadParameter(f"step sconosciuto: {from_step}", param_hint="--from-step")
    pipeline = _pipeline(config, webinar_id, overrides)
    try:
        outcome = pipeline.run(
            video, webinar_id, presenter, category=category, force=force, from_step=from_step
        )
    except (PipelineError, WorkspaceError, StepFailed, DagError) as exc:
        _fail(str(exc))
    _report(outcome)


@app.command()
def status(webinar_id: IdArg, config: ConfigOpt = None) -> None:
    """Mostra stato, durata e costo stimato di ogni step."""
    pipeline = _pipeline(config, webinar_id)
    try:
        views = pipeline.status(webinar_id)
    except (PipelineError, WorkspaceError) as exc:
        _fail(str(exc))
    typer.echo(f"{'STEP':<12} {'STATO':<22} {'DURATA':>8} {'COSTO':>9}")
    total = 0.0
    in_progress = False
    for v in views:
        rec = v.record
        duration = rec.duration_seconds
        if rec.alive():
            in_progress, label = True, "in corso"
            if rec.started_at is not None:
                duration = (utcnow() - rec.started_at).total_seconds()
        else:
            label = STATUS_LABELS[rec.status] + (" (da rifare)" if v.stale else "")
        total += rec.cost_usd
        typer.echo(
            f"{v.name:<12} {label:<22} {format_duration(duration):>8} "
            f"{'$' + format(rec.cost_usd, '.2f'):>9}"
        )
        if v.record.status == "failed" and v.record.error:
            typer.echo(f"{'':<12} ↳ {v.record.error}")
    typer.echo(f"{'TOTALE':<12} {'':<22} {'':>8} {'$' + format(total, '.2f'):>9}")
    if in_progress:
        typer.echo("Elaborazione in corso: rilancia `pillole status` più tardi.")


@app.command()
def stima(
    video: Annotated[Path, typer.Argument(help="Video del webinar (mp4).")],
    blur: Annotated[
        bool | None, typer.Option("--blur/--no-blur", help="Con o senza blur (default: config).")
    ] = None,
    langs: Annotated[str | None, typer.Option(help="Lingue, es. it,en")] = None,
    config: ConfigOpt = None,
) -> None:
    """Stima tempi e costi di un run completo, senza chiamare alcun servizio."""
    try:
        pipeline = Pipeline(Settings.load(config, _overrides(blur, langs)))
        fc = pipeline.estimate_video(video)
    except (ConfigError, PipelineError, ProbeError) as exc:
        _fail(str(exc))
    for line in table(fc, f"Stima per {video.name}"):
        typer.echo(line)
    typer.echo("Costi in USD con i prezzi di `prezzi:` in config.yaml; tempi su questa macchina.")
    if not any(s.basis != "predefinito" for s in fc.steps):
        typer.echo("Nessun run precedente: tempi indicativi, si affinano dopo il primo run.")


@app.command()
def transcribe(webinar_id: IdArg, force: ForceOpt = False, config: ConfigOpt = None) -> None:
    """Estrae l'audio e trascrive in italiano."""
    _run_step(webinar_id, "transcribe", force, config)


@app.command()
def segment(webinar_id: IdArg, force: ForceOpt = False, config: ConfigOpt = None) -> None:
    """Divide la trascrizione in pillole per argomento."""
    _run_step(webinar_id, "segment", force, config)


@app.command()
def dub(webinar_id: IdArg, force: ForceOpt = False, config: ConfigOpt = None) -> None:
    """Traduce e doppia in inglese."""
    _run_step(webinar_id, "dub", force, config)


@app.command()
def render(
    webinar_id: IdArg,
    pillola: Annotated[int | None, typer.Option(help="Solo questa pillola.")] = None,
    lang: Annotated[str | None, typer.Option(help="Solo questa lingua: it|en.")] = None,
    blur: Annotated[bool | None, typer.Option("--blur/--no-blur", help="Con o senza blur.")] = None,
    langs: Annotated[str | None, typer.Option(help="Lingue, es. it,en")] = None,
    force: ForceOpt = False,
    config: ConfigOpt = None,
) -> None:
    """Esporta le pillole MP4 e i metadati."""
    if lang is not None and lang not in ("it", "en"):
        raise typer.BadParameter("usa --lang it oppure --lang en", param_hint="--lang")
    pipeline = _pipeline(config, webinar_id, _overrides(blur, langs))
    filtered = pillola is not None or lang is not None
    try:
        outcome = pipeline.run(
            None, webinar_id, until="render", force=["render"] if force or filtered else (),
            only_pillola=pillola, only_lang=lang,
        )  # fmt: skip
    except (PipelineError, WorkspaceError, StepFailed, DagError) as exc:
        _fail(str(exc))
    _report(outcome)


@app.command()
def voci(
    webinar_id: IdArg,
    voices: Annotated[
        str | None, typer.Option("--voci", help="Voci da provare, es. Kore,Charon,Puck.")
    ] = None,
    text: Annotated[
        str | None, typer.Option("--testo", help="Testo inglese da leggere (default: dal webinar).")
    ] = None,
    config: ConfigOpt = None,
) -> None:
    """Genera la stessa frase inglese con più voci, per scegliere quella del doppiaggio."""
    pipeline = _pipeline(config, webinar_id)
    names = [v.strip() for v in voices.split(",") if v.strip()] if voices else list(DEFAULT_VOICES)
    sample = text or sample_text(pipeline.workspace(webinar_id).dub_timeline)
    out = pipeline.output_root / webinar_id / "voci"
    typer.echo(f'Testo: "{sample}"')
    try:
        results = compare_voices(pipeline.settings, names, sample, out)
    except ConfigError as exc:
        _fail(str(exc))
    for r in results:
        if r.path is not None and r.duration is not None:
            typer.echo(f"  {r.voice:<10} {r.duration:4.1f} s   {r.path}")
        else:
            typer.echo(f"  {r.voice:<10} non disponibile: {r.error}")
    current = pipeline.settings.gemini.tts_voice
    typer.echo(f"Voce attuale: {current}. Per cambiarla scrivi in config.yaml, per esempio:")
    typer.echo("  gemini: {tts_voice: Charon}")
    typer.echo("Il prossimo `pillole run` rifà solo il doppiaggio e le pillole inglesi.")


@blur_app.command("detect")
def blur_detect(webinar_id: IdArg, force: ForceOpt = False, config: ConfigOpt = None) -> None:
    """Rileva i dati personali a schermo."""
    _run_step(webinar_id, "blur_detect", force, config)


def _review(webinar_id: str, config: Path | None) -> BlurReview:
    pipeline = _pipeline(config, webinar_id)
    try:
        pills = pipeline.output_root / webinar_id
        return BlurReview(pipeline.workspace(webinar_id), pipeline.settings, pills)
    except (BlurError, ArtifactError) as exc:
        _fail(str(exc))


def _clock(seconds: float) -> str:
    return format_duration(seconds) if seconds >= 1 else f"{seconds:.1f}s"


@blur_app.command("report")
def blur_report(webinar_id: IdArg, config: ConfigOpt = None) -> None:
    """Genera il report HTML degli elementi oscurati (contiene dati personali: resta in work/)."""
    path = _review(webinar_id, config).report()
    typer.echo(f"Report: {path}")


@blur_app.command("list")
def blur_list(
    webinar_id: IdArg,
    pillola: Annotated[int | None, typer.Option(help="Solo questa pillola.")] = None,
    config: ConfigOpt = None,
) -> None:
    """Elenca gli elementi da oscurare."""
    rows = _review(webinar_id, config).items(pillola)
    if not rows:
        typer.echo("Nessun elemento.")
    for r in rows:
        i = r.item
        state = "  " if i.enabled else "✗ "
        pills = ",".join(map(str, r.pillole)) or "-"
        typer.echo(f"{state}{i.id}  {_clock(i.start):>7}-{_clock(i.end):<7}  pill.{pills:<5} "
                   f"{i.category:<15} {i.text or '[riquadro]'}")  # fmt: skip


@blur_app.command("add")
def blur_add(
    webinar_id: IdArg,
    text: Annotated[str | None, typer.Option(help="Testo da oscurare (match fuzzy).")] = None,
    box: Annotated[str | None, typer.Option(callback=_box, help="Riquadro x1,y1,x2,y2.")] = None,
    from_: Annotated[str | None, typer.Option("--from", callback=_time, help="Da (tempo).")] = None,
    to: TimeOpt = None,
    config: ConfigOpt = None,
) -> None:
    """Aggiunge un elemento da oscurare, per testo o per riquadro."""
    if (text is None) == (box is None):
        raise typer.BadParameter("indica esattamente uno tra --text e --box")
    if box is not None and (from_ is None or to is None):
        raise typer.BadParameter("--box richiede --from e --to")
    review = _review(webinar_id, config)
    start = float(from_) if from_ is not None else None
    end = float(to) if to is not None else None
    try:
        if text is not None:
            added = review.add_text(text, start, end)
            typer.echo(f"Aggiunti {len(added)} elementi: {', '.join(i.id for i in added)}")
        else:
            assert box is not None and start is not None and end is not None
            x1, y1, x2, y2 = (int(v) for v in box.split(","))
            item = review.add_box((x1, y1, x2, y2), start, end)
            typer.echo(f"Aggiunto {item.id}")
    except BlurError as exc:
        _fail(str(exc))


@blur_app.command("remove")
def blur_remove(
    webinar_id: IdArg,
    blur_ids: Annotated[list[str], typer.Argument(help="ID, es. B0042.")],
    config: ConfigOpt = None,
) -> None:
    """Disattiva elementi (senza cancellarli)."""
    try:
        _review(webinar_id, config).set_enabled(blur_ids, False)
    except BlurError as exc:
        _fail(str(exc))
    typer.echo(f"Disattivati: {', '.join(i.upper() for i in blur_ids)}")


@blur_app.command("restore")
def blur_restore(
    webinar_id: IdArg,
    blur_ids: Annotated[list[str], typer.Argument(help="ID, es. B0042.")],
    config: ConfigOpt = None,
) -> None:
    """Riattiva elementi disattivati."""
    try:
        _review(webinar_id, config).set_enabled(blur_ids, True)
    except BlurError as exc:
        _fail(str(exc))
    typer.echo(f"Riattivati: {', '.join(i.upper() for i in blur_ids)}")


@blur_app.command("check")
def blur_check(webinar_id: IdArg, force: ForceOpt = False, config: ConfigOpt = None) -> None:
    """Leak check sulle pillole renderizzate (OCR + rilevatori); aggiorna il report."""
    _run_step(webinar_id, "blur_check", force, config)
