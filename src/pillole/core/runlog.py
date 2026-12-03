"""Per-run log: a full text log and a JSON summary in `work/<ID>/logs/`.

The text log gets every line at DEBUG from pillole and INFO+ from libraries (one line per HTTP
call), with timestamps; the terminal shows library lines only with `--verbose`. The JSON summary
is rewritten after every step, so an interrupted run still leaves a readable one. Neither holds
transcript or on-screen text: steps report counts and categories only.
"""

from __future__ import annotations

import logging
import os
import platform
import re
import shutil
import socket
import subprocess
from datetime import datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from pillole.core.artifacts import atomic_write_json
from pillole.core.config import Settings
from pillole.core.estimate import Forecast, clock
from pillole.core.probe import SourceInfo
from pillole.core.state import StepRecord, utcnow
from pillole.core.steps import RunListener
from pillole.core.workspace import Workspace

log = logging.getLogger(__name__)

SUMMARY_VERSION = 1
LIBRARY_LOGGERS = ("httpx", "httpx2", "httpcore", "httpcore2", "google_genai", "google.genai")
FILE_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
CONSOLE_LEVEL_PREFIX = {logging.DEBUG: "debug: ", logging.WARNING: "ATTENZIONE: ",
                        logging.ERROR: "ERRORE: ", logging.CRITICAL: "ERRORE: "}  # fmt: skip

_URL_SECRET = re.compile(r"([?&](?:upload_id|key|api_key|token|access_token)=)[^&\s\"']+")

OUTCOME_RUNNING = "in corso"
OUTCOME_DONE = "completato"
OUTCOME_FAILED = "fallito"
OUTCOME_INTERRUPTED = "interrotto"
OUTCOME_STOPPED = "fermo"


def _is_library(name: str) -> bool:
    return any(name == lib or name.startswith(lib + ".") for lib in LIBRARY_LOGGERS)


class ConsoleFormatter(logging.Formatter):
    """Plain message for INFO; a short Italian prefix for debug lines, warnings and errors."""

    def format(self, record: logging.LogRecord) -> str:
        return CONSOLE_LEVEL_PREFIX.get(record.levelno, "") + super().format(record)


class ConsoleFilter(logging.Filter):
    """Library chatter (one line per HTTP call) reaches the terminal only with --verbose."""

    def __init__(self, verbose: bool) -> None:
        super().__init__()
        self.verbose = verbose

    def filter(self, record: logging.LogRecord) -> bool:
        return self.verbose or record.levelno >= logging.WARNING or not _is_library(record.name)


class FileFilter(logging.Filter):
    """DEBUG from pillole, INFO and above from everything else (library DEBUG is wire noise).

    Upload session ids and any key in a logged URL are masked: the log may be shared.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno < logging.INFO and not record.name.startswith("pillole"):
            return False
        if _is_library(record.name):
            message = record.getMessage()
            masked = _URL_SECRET.sub(r"\1***", message)
            if masked != message:
                record.msg, record.args = masked, None
        return True


def configure_console(verbose: bool, handler: logging.Handler | None = None) -> None:
    """Root logger at DEBUG (the run log needs everything); the terminal handler filters."""
    root = logging.getLogger()
    for old in [h for h in root.handlers if getattr(h, "_pillole_console", False)]:
        root.removeHandler(old)
    if handler is None:
        handler = logging.StreamHandler()
        handler.setFormatter(ConsoleFormatter())
    handler.setLevel(logging.DEBUG if verbose else logging.INFO)
    handler.addFilter(ConsoleFilter(verbose))
    handler._pillole_console = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)


def _reserve(directory: Path) -> str:
    """A free `<AAAAMMGG-HHMMSS>[-N]` name, claimed atomically (two runs in the same second)."""
    base, n = datetime.now().strftime("%Y%m%d-%H%M%S"), 1
    while True:
        stamp = base if n == 1 else f"{base}-{n}"
        try:
            (directory / f"{stamp}.json").open("x").close()
            return stamp
        except FileExistsError:
            n += 1


def _git_commit() -> str | None:
    if shutil.which("git") is None:
        return None
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).parent,
            capture_output=True, text=True, timeout=5, check=False,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def _ffmpeg_version() -> str | None:
    if shutil.which("ffmpeg") is None:
        return None
    try:
        out = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=10,
                             check=False)  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None
    words = out.stdout.split()
    return words[2] if len(words) > 2 and words[:2] == ["ffmpeg", "version"] else None


def versions() -> dict[str, str | None]:
    try:
        own = metadata.version("pillole")
    except metadata.PackageNotFoundError:
        own = None
    return {"pillole": own, "git": _git_commit(), "python": platform.python_version(),
            "ffmpeg": _ffmpeg_version()}  # fmt: skip


def machine() -> dict[str, Any]:
    return {"host": socket.gethostname(), "cpu": os.cpu_count(), "system": platform.platform(),
            "codespaces": os.environ.get("CODESPACES") == "true"}  # fmt: skip


def settings_summary(settings: Settings) -> dict[str, Any]:
    """Effective settings; names kept visible in the blur are reduced to a count."""
    data = settings.model_dump(mode="json")
    keep = data.get("blur", {}).get("keep_visible", {})
    keep["names"] = len(keep.get("names", []))
    data.pop("fake", None)
    return data


def video_summary(source: SourceInfo) -> dict[str, Any]:
    size = Path(source.path).stat().st_size if Path(source.path).exists() else None
    return {
        "file": Path(source.path).name, "seconds": round(source.duration, 1),
        "resolution": f"{source.width}x{source.height}", "fps": round(source.fps, 3),
        "mb": round(size / 2**20, 1) if size is not None else None,
    }  # fmt: skip


def _step_summary(rec: StepRecord, fc: Forecast | None, name: str) -> dict[str, Any]:
    est = fc.step(name) if fc else None
    return {
        "status": rec.status,
        "started_at": rec.started_at.isoformat() if rec.started_at else None,
        "finished_at": rec.finished_at.isoformat() if rec.finished_at else None,
        "seconds": round(rec.duration_seconds, 1) if rec.duration_seconds is not None else None,
        "cost_usd": round(rec.cost_usd, 4),
        "forecast_seconds": round(est.seconds) if est else None,
        "forecast_cost_usd": round(est.cost_usd, 4) if est else None,
        "usage": {k: round(v, 2) for k, v in rec.usage.items() if k != "cost_usd"},
        "details": rec.details,
        "error": rec.error,
    }  # fmt: skip


class RunLog(RunListener):
    """Owns the run's `.log` file handler and keeps the `.json` summary up to date."""

    def __init__(self, ws: Workspace, settings: Settings, command: str | None) -> None:
        ws.logs.mkdir(parents=True, exist_ok=True)
        stamp = _reserve(ws.logs)
        self.text_path, self.json_path = ws.logs / f"{stamp}.log", ws.logs / f"{stamp}.json"
        self._ws, self._settings = ws, settings
        self._handler: logging.FileHandler | None = None
        self._started = utcnow()
        self.forecast: Forecast | None = None
        self._steps: dict[str, StepRecord] = {}
        self._planned: list[str] = []
        self._summary: dict[str, Any] = {
            "version": SUMMARY_VERSION, "webinar_id": ws.webinar_id,
            "command": command or "pillole (da libreria)", "outcome": OUTCOME_RUNNING,
            "error": None, "started_at": self._started.isoformat(), "finished_at": None,
            "seconds": None, "log": self.text_path.name, "versions": versions(),
            "machine": machine(), "video": None, "settings": settings_summary(settings),
            "forecast": None, "planned_steps": [], "steps": {}, "totals": {}, "outputs": [],
        }  # fmt: skip

    # lifecycle -------------------------------------------------------------------------

    def open(self) -> RunLog:
        handler = logging.FileHandler(self.text_path, encoding="utf-8")
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(logging.Formatter(FILE_FORMAT))
        handler.addFilter(FileFilter())
        root = logging.getLogger()
        if root.level > logging.DEBUG or root.level == logging.NOTSET:
            root.setLevel(logging.DEBUG)  # library use without the CLI: the file still gets all
        root.addHandler(handler)
        self._handler = handler
        s = self._summary
        log.debug("run %s: %s", self._ws.webinar_id, s["command"])
        log.debug("versioni %s · macchina %s, %s CPU", s["versions"], s["machine"]["host"],
                  s["machine"]["cpu"])  # fmt: skip
        self._write()
        return self

    def close(self) -> None:
        if self._handler is not None:
            logging.getLogger().removeHandler(self._handler)
            self._handler.close()
            self._handler = None

    def set_video(self, source: SourceInfo) -> None:
        self._summary["video"] = video_summary(source)

    def set_plan(self, steps: list[str], fc: Forecast) -> None:
        self._planned, self.forecast = steps, fc
        self._summary["planned_steps"], self._summary["forecast"] = steps, fc.as_dict()
        self._write()

    def finish(self, outcome: str, error: str | None = None, outputs: Path | None = None) -> None:
        end = utcnow()
        self._summary.update(
            outcome=outcome, error=error, finished_at=end.isoformat(),
            seconds=round((end - self._started).total_seconds(), 1),
        )  # fmt: skip
        if outputs is not None and outputs.is_dir():
            self._summary["outputs"] = [
                {"file": p.name, "mb": round(p.stat().st_size / 2**20, 2)}
                for p in sorted(outputs.iterdir()) if p.is_file()
            ]  # fmt: skip
        self._write()
        for line in self.comparison():
            log.info(line)
        log.info("Log del run: %s (riepilogo %s)", self.text_path, self.json_path.name)

    # RunListener -----------------------------------------------------------------------

    def _position(self, name: str) -> str:
        if name in self._planned:
            return f"[{self._planned.index(name) + 1}/{len(self._planned)}] "
        return ""

    def step_started(self, name: str, record: StepRecord) -> None:
        self._steps[name] = record
        est = self.forecast.step(name) if self.forecast else None
        hint = f" (stima ~{clock(est.seconds)})" if est else ""
        log.info("%s%s: avvio%s", self._position(name), name, hint)
        self._write()

    def step_finished(self, name: str, record: StepRecord) -> None:
        self._steps[name] = record
        seconds = record.duration_seconds or 0.0
        log.info("%s%s: completato in %s · $%.2f", self._position(name), name, clock(seconds),
                 record.cost_usd)  # fmt: skip
        log.debug("%s: uso %s · dettagli %s", name, record.usage, record.details)
        self._write()

    def step_failed(self, name: str, record: StepRecord) -> None:
        self._steps[name] = record
        log.error("%s%s: fallito dopo %s: %s", self._position(name), name,
                  clock(record.duration_seconds or 0.0), record.error)  # fmt: skip
        self._write()

    # summary ---------------------------------------------------------------------------

    def _totals(self) -> dict[str, Any]:
        done = [r for r in self._steps.values() if r.duration_seconds is not None]
        fc = self.forecast
        return {
            "steps_seconds": round(sum(r.duration_seconds or 0.0 for r in done), 1),
            "cost_usd": round(sum(r.cost_usd for r in self._steps.values()), 4),
            "forecast_seconds": round(fc.seconds) if fc else None,
            "forecast_cost_usd": round(fc.cost_usd, 4) if fc else None,
        }

    def _write(self) -> None:
        self._summary["steps"] = {n: _step_summary(r, self.forecast, n)
                                  for n, r in self._steps.items()}  # fmt: skip
        self._summary["totals"] = self._totals()
        try:
            atomic_write_json(self.json_path, self._summary)
        except OSError as exc:  # a full disk must not turn a good run into a failed one
            log.warning("riepilogo del run non scritto: %s", exc)

    def comparison(self) -> list[str]:
        """Forecast vs actual for the steps that ran, as table lines."""
        if not self._steps:
            return []
        lines = ["Consuntivo (stima → reale):",
                 f"  {'STEP':<12} {'TEMPO':>17} {'COSTO':>17}"]  # fmt: skip
        for name, rec in self._steps.items():
            est = self.forecast.step(name) if self.forecast else None
            lines.append(_comparison_row(name, est.seconds if est else None,
                                         rec.duration_seconds, est.cost_usd if est else None,
                                         rec.cost_usd))  # fmt: skip
        fc = self.forecast
        total_seconds = sum(r.duration_seconds or 0.0 for r in self._steps.values())
        total_cost = sum(r.cost_usd for r in self._steps.values())
        lines.append(_comparison_row("TOTALE", fc.seconds if fc else None, total_seconds,
                                     fc.cost_usd if fc else None, total_cost))  # fmt: skip
        return lines


def _comparison_row(name: str, est_s: float | None, real_s: float | None,
                    est_c: float | None, real_c: float) -> str:  # fmt: skip
    def t(v: float | None) -> str:
        return "?" if v is None else clock(v)

    def c(v: float | None) -> str:
        return "?" if v is None else f"${v:.2f}"

    time_col = f"~{t(est_s)} → {t(real_s)}"
    cost_col = f"{c(est_c)} → {c(real_c)}"
    return f"  {name:<12} {time_col:>17} {cost_col:>17}"
