# Implementation Plan: webinar-pillole (all modules)

## Context
Inputs: `docs/specs/` (CAPABILITY_MAP plus SPEC-core, SPEC-transcribe, SPEC-blur, SPEC-dub). **SPEC-segment and SPEC-render do not exist yet**, so this plan adds a short spec task, approved by the user, before each of those modules. Tasks are tracked in `tasks/todo.md`.

Environment facts checked in the cloud planning container: `uv`, `ffmpeg`/`ffprobe` and `python3.12` are present. The container has 4 cores, so the blur performance target (8-core Codespaces) can't be measured here.

## Spec gaps found, with the default this plan adopts
Each one needs an OK through plan approval, because several touch "ask first" items.
1. **Step staleness (core):** the spec says "that step and all following steps" go stale. This plan uses a DAG instead, with staleness reaching only the step's descendants. Example: changing `blur.*` must not invalidate `dub`.
   Edges: `probe→transcribe→segment→dub→render`, `probe→blur_detect→render`, `render→blur_check`.
   `blur_check` is **added** to the graph, because `run` must exit with a non-zero code on a leak.
   A manual blur edit (add/remove/restore) changes the manifest hash, which makes `render` stale but not `blur_detect`.
2. **The leak check shares detection's blind spots (blur):** it uses the same OCR and detectors, so text the OCR misreads during detection is also missed by the check.
   Fix: `make_fixture_video.py` also writes `ground_truth.json` (the PII strings with their boxes and times, plus the keep-visible items). Success criteria 1–2 on the synthetic video are then checked against ground truth, with the self-OCR leak check kept as a second layer.
3. **The OCR cache is missing from the workspace (blur):** `blur add --text` searches "OCR results already saved", but no artifact holds them. The plan adds `blur/ocr.jsonl` (with `schema_version`), which is a schema addition.
4. **Dedup on a global frame diff misses small changes (blur):** a tooltip showing an email changes less than 1% of the pixels. The plan uses a tiled diff (16×9 grid): if any tile changes, OCR runs on that frame.
5. **Manifest identity across reruns (blur):** IDs `B####` are assigned monotonically and never reused. The plan defines the merge rule for "coincides with a disabled entry": same category, normalized text matches, time ranges overlap, and box IoU ≥ 0.3.
6. **Timelines for freeze frames and blur (dub/render):** blur is applied in *source* time first. Freeze frames are then inserted by duplicating the frame that is already blurred. Render keeps a single source→output time map for this.
7. **UI-label glossary (dub):** the LLM can't reliably tell which words are on-screen labels. The plan adds the config key `dub.glossary` (a YAML list of IT labels) and passes it to the translation prompt.
8. **Offline end-to-end:** each registry (STT/TTS/LLM) gets a `fake` provider that replays fixtures. The synthetic video ships with a scripted transcript, so `pillole run` works in tests without API calls.

## Decisions taken during implementation
1. **Retry count** follows SPEC-transcribe literally ("retried up to 3 times"): 1 call + 3 retries (1 s, 2 s, 4 s), only on `TransientError`. Auth and other permanent errors fail at once.
2. **`state.json`** adds the status `skipped` (for disabled steps, e.g. `--no-blur`) and stores `video` and `presenter`, so `pillole transcribe <ID>` and similar commands reuse them.
3. **Config fingerprints** use dotted keys (`providers.stt`, `blur.style`, …), so changing the TTS voice does not re-transcribe and changing `blur.style` does not re-run detection.
4. **Test-only config section `fake:`** gives the fixture paths for the `fake` providers.
5. **CLI exit codes:** 1 = failure, 2 = command not implemented yet, 3 = pipeline stopped at an unimplemented step.
6. **Provider API shapes** were checked against the official SDK sources (`azure-ai-transcription` 1.0.0, `elevenlabs` 2.80.0, `google-genai` 3.6.1), because the docs sites are unreachable from the cloud container. Only `google-genai` is a runtime dependency; Azure and ElevenLabs go through `httpx`.
7. **Azure STT:** api-version `2025-10-15`, a guard at 250 MB (the SDK documents < 2 h and < 250 MB). No request flag for word timestamps exists in that version. If a phrase comes back without `words`, word times are interpolated by token length and a warning is logged. The first live run must confirm that words are returned.
8. **ElevenLabs STT:** keeps `scribe_v2` from SPEC-core. The ElevenLabs docs say Scribe v3 supersedes it, so switching only takes `elevenlabs.stt_model: scribe_v3`.
9. **Gemini STT** (verified live on 2026-12-02 on a 1:48 Italian clip: 210 words, transcribed through to the end, invariants OK, about 6 s per chunk). The client must target the **`v1beta`** API, because `v1` rejects `audioTranscriptionConfig` with HTTP 400. Word timestamps come back at 0.1 s resolution. It uses chunks of 10 min with 5 s overlap. Word timestamps are documented as experimental, limited to 30 min per file and possibly less accurate. A chunk whose last word ends more than 60 s before the chunk end logs a possible-truncation warning.
10. **STT costs** in `state.json` are per-hour list-price *estimates* (constants in each provider), not billed amounts.
11. **Sentences** are also split when longer than 30 s, at their largest pause, so that cuts and dub timing never depend on one huge unpunctuated sentence.
13. **Segment** (verified live on 2026-12-02): Gemini `gemini-3.8-flash` with JSON-schema output, then deterministic validation and up to 2 repair rounds. On the 1:48 clip it found `altro` (0.5 s opening fragment) and one `tutorial` of 106 s, with sensible IT/EN titles, in about 27 s for about $0.01 (estimate).
14. **Render** decodes with ffmpeg at constant fps instead of PyAV (one less dependency, VFR-safe). Pads are 0.2 s / 0.4 s and are clamped to neighbouring speech. Checkpoint B passed offline. On the live clip it produced one 106.2 s 720p IT pill with metadata, in about 20 s of render time.
15. **Run flags persist per webinar:** `--no-blur`, `--langs` and `--category` given to `pillole run` are saved in `state.json` and reapplied by `status`, `render` and the step commands. A flag given to a later command wins.
16. **Blur** (Phase 5):
    - **OCR engine:** RapidOCR 3.10 on ONNX, with the models bundled in the wheel.
    - **Classification:** each distinct line goes to the LLM once, in batches of 150, with a cache.
    - **Padding:** bounded by the neighbouring analysed frames, so boxes never spill into the previous or next screen.
    - **Live run on the user's clip** (2026-12-02):
      - 50 frames analysed; 2 people's names found in an Outlook notification and blurred; leak check clean.
      - Timings on 4 cores: `blur_detect` 2:39 and `blur_check` 2:30, for 1:48 of video.
      - That is about 1.5× the video duration per pass, over the ≤ 1× target, because each frame is dense with text (~3 s of OCR per frame).
      - On 8-core Codespaces it is still to be measured. If it is too slow, OCR only the changed tiles.
21. **Run log, forecast and progress** (requested before the PR is ready, 2026-12-03):
    - Every run that executes steps writes `work/<ID>/logs/<AAAAMMGG-HHMMSS>.log` (pillole at DEBUG, libraries at INFO, with timestamps) and a `.json` summary rewritten after each step: command, outcome, versions, machine, video, settings, forecast, per-step usage/cost/details, totals, outputs. No transcript or on-screen text goes in either.
    - Library lines reach the terminal only with `--verbose`: a filter on the console handler, so the file still gets them.
    - Prices live in `prezzi:` (USD); providers price their own usage from there.
    - Forecast = fixed part + rate × unit (video, pill or output minutes), with starting rates measured on 4 cores. Each completed step appends its real time and usage to `work/stime.json`; the forecast scales the default by the median of actual ÷ default over the last 10 runs with the same providers and models (a factor, not a refitted rate, so a short clip does not leave a fixed part larger than the run). After the live check, segment defaults were refitted on the two real runs (1.8 min → 27 s, 26 min → ~60 s).
    - `pillole stima <video>` reads the video with ffprobe only. A run prints the same table at the start and "stima → reale" at the end.
    - Progress: rich bars when stderr is a terminal, otherwise a line every 30 s (which also goes to the run log). Instrumented: Gemini STT chunks, OCR, dub sentences, render frames, leak check; untracked steps move against their forecast. `blur/progress.py` is gone.
    - English voice default: Aoede, chosen by the user from `pillole voci`.
20. **Polish after the first full run on Codespaces** (26-minute webinar, 4 pills in IT and EN with `--no-blur`):
    - Library logs are silenced unless `--verbose`. The Google SDK logs as `httpx2`, which is now included, and onnxruntime warnings are hidden too.
    - File names are shortened at whole words, without a trailing "e"/"di"/….
    - New command `pillole voci <ID>` compares 6 Gemini voices on the webinar's first English sentences. All 6 were verified live; an unknown voice is reported, not fatal.
19. **Dub** (Phase 6, live on the user's clip on 2026-12-02):
    - 15 sentences translated and voiced by Gemini (`gemini-3.8-flash` + `gemini-3.8-flash-tts`, voice `Kore`) in 29 s for about $0.02.
    - English came out shorter than Italian everywhere: no speed-up, no freeze.
    - The EN pill is 106.2 s long, with audio and video matching.
    - Azure and ElevenLabs TTS are deferred.
    - The blur is paused at the user's request (runs use `--no-blur`).
18. **Interruptions** (seen on Codespaces when it stopped for inactivity):
    - OCR writes `blur/ocr.partial.jsonl` as it goes. A rerun resumes from the last analysed frame, and a complete cache for the same video and settings is reused.
    - `blur_detect` and `blur_check` log progress and an ETA every 30 s.
    - `status` tells "in corso" from "interrotto" using the step's pid/host.
17. **`--blur/--no-blur`:** a saved `--no-blur` can be undone with `--blur`.
12. **Pause splits** (approved 2026-12-02 after the live run): a pause > 0.8 s splits a sentence only if both pieces last ≥ 1.5 s; shorter fragments merge into the neighbour. Punctuation breaks always apply. On the live clip this took 20 sentences down to 16 and removed one-word sentences such as "e". SPEC-transcribe is updated to match.

## Architecture decisions
1. **Render** is one pass per pillola. PyAV decodes the source range, OpenCV fills the blur boxes (interpolated between track points), and raw frames are piped to `ffmpeg` (libx264, `crf`/`preset` from config), which muxes the audio track. Cuts re-encode, because stream-copy cuts land on keyframes and break sentence-boundary cuts.
2. **EN audio** is assembled in numpy at output-timeline positions. Each clip is stretched with ffmpeg `atempo`, never beyond `1 + max_stretch`.
3. **Provider HTTP** goes through `httpx` (Azure STT/TTS, ElevenLabs) and `google-genai` (Gemini). A shared retry helper does 3 attempts with exponential backoff, then the step is marked `failed` with an Italian CLI message.
4. **Fuzzy match** for `blur add --text` uses stdlib `difflib`, and the HTML report uses stdlib `html` plus string templates. This avoids two dependencies.
5. **The PII classifier** sits behind a `PiiClassifier` Protocol in the registry (`llm` is the default), so a local classifier can be added later without changes elsewhere.

**New dependencies (ask-first, approved together with the plan):**
1. Runtime: `typer`, `pydantic`, `pydantic-settings`, `pyyaml`, `httpx`, `google-genai`, `av`, `opencv-python-headless`, `numpy`, `rapidocr` + `onnxruntime`.
2. Dev: `pytest`, `pytest-cov`, `respx`, `ruff`, `mypy`.

Package names and versions are to be re-verified when implementing; for example the RapidOCR package changed names in v2.

## Task list
Verification for every task: `uv run pytest`, `uv run ruff check . && uv run ruff format --check .` and `uv run mypy src` all pass. Sizes: S = 1–2 files, M = 3–5 files.

### Phase 0: Bootstrap
- [ ] **T1 Project skeleton (S).** `pyproject.toml` (py3.12, deps, pytest markers `live`, coverage config), `.gitignore` (`work/ output/ input/ .env *.mp4 *.mov`), `config.example.yaml`, `.env.example`, empty package `src/pillole/`. AC: `uv sync` succeeds; `uv run pytest` runs 0 tests green; `uv run pillole --help` prints.

### Phase 1: core
- [ ] **T2 Settings (M).** `core/config.py`: precedence flag > `PILLOLE_*` env > YAML > defaults; secrets env-only (setting a key in YAML is a validation error); `Settings.load(path, overrides=)`. AC: precedence test across all 4 layers; secret-in-YAML rejected.
- [ ] **T3 Workspace + artifacts (M).** `core/workspace.py`, `core/artifacts.py`: `work/<id>/` layout, atomic write (temp + `os.replace`), `Artifact` base model with `schema_version`, `probe` step writing `source.json` via ffprobe. AC: an interrupted write never leaves a partial file (test kills mid-write); probe on a fixture returns duration/fps/resolution.
- [ ] **T4 State + step DAG (M).** `core/state.py`, `core/steps.py`: per-step status, input hashes, config-section hash, start/end, estimated cost; skip when done and hashes match; `--force`, `--from-step`; staleness reaches descendants only (gap 1). AC: unit tests for skip, stale propagation, failed→resume; coverage ≥80%.
- [ ] **T5 Provider registry + fakes + retry (M).** `core/registry.py`, `core/retry.py`, Protocols `Transcriber`, `Synthesizer`, `Llm`, `PiiClassifier`; `fake` providers. AC: unknown provider name gives a clear error; retry gives up after 3 attempts and the step ends `failed`.
- [ ] **T6 CLI + Pipeline + status (M).** `cli.py` (Typer, all commands stubbed per SPEC-core), `pipeline.py`, `core/timeparse.py` (`mm:ss`, `hh:mm:ss`, seconds). AC: `pillole status` shows status/duration/cost per step; the CLI has no business logic (it calls `Pipeline`).

**Checkpoint A:** core coverage ≥80%; `pillole run` on any mp4 runs `probe` and stops cleanly at unimplemented steps.

### Phase 2: transcribe
- [ ] **T7 Audio + transcript model + normalize (M).** FLAC mono 16 kHz extraction; `Transcript` model; sentence builder (punctuation + pause > 0.8 s); invariant validator (chronological, no overlap, sentences cover their words). AC: SPEC-transcribe criterion 2 as property-style tests.
- [ ] **T8 Azure STT (S).** Fast transcription via httpx; recorded-response contract test. AC: criterion 1 for azure; `live` test against the real API.
- [ ] **T9 ElevenLabs STT (S).** Scribe, `timestamps_granularity=word`. AC: criterion 1 for elevenlabs.
- [ ] **T10 Gemini STT with chunking (M).** 10 min chunks, 5 s overlap, dedup on the overlap. AC: criteria 1 and 3 (no duplicated or lost words in the overlap fixture).

### Phase 3: segment
- [ ] **T11 Write SPEC-segment (S, user approval required).** Proposed `segments.json`: `id`, `start/end_sentence_id`, `start/end`, `type` (taxonomy TBD, e.g. content|intro|qa|smalltalk), `title_{it,en}`, `description_{it,en}`, `tags`. Rules: cut only on sentence boundaries; `min_seconds` ≤ duration ≤ `hard_max_seconds`; prefer ≤ `target_max_seconds`; no overlap.
- [ ] **T12 Segmenter + validate/repair (M).** One LLM call on the sentence list (a 60-min transcript of about 15k tokens fits); `validate.py` enforces the rules and re-prompts with the specific violations up to 2 times, then fails. AC: validate coverage ≥80%; fake-LLM tests for an invalid→repaired response.

### Phase 4: first IT pillola end-to-end (milestone in the map)
- [ ] **T13 Write SPEC-render (S, user approval required).** Output naming `output/<id>/<NN>_<slug>_<lang>.mp4`; `metadata.json`/`.csv` fields (incl. `blur_enabled`, source start/end, lang, title, description, tags, duration); source→output time map; render inputs hashed (segments, manifest, timeline).
- [ ] **T14 Synthetic fixture video (M).** `scripts/make_fixture_video.py`: a fake hotel-management UI (guest table, emails, booking numbers, scroll, popup with email, presenter name, hotel names, prices), a scripted transcript for the fake STT, `ground_truth.json` (gap 2). Generated at test time, never committed. AC: deterministic output for a fixed seed; the ground truth matches the rendered positions.
- [ ] **T15 Render IT without blur (M).** `render/cut.py`, `render/mux.py`: one-pass pipeline (decision 1). AC: pillola durations match segment boundaries ±1 frame; audio/video in sync.
- [ ] **T16 Export + pipeline wiring (S).** `render/export.py` writes metadata JSON/CSV; `run --no-blur --langs it` works end-to-end with fakes. AC: integration test on the fixture produces pillole of 60–900 s and both metadata files with `blur_enabled: false`.

**Checkpoint B:** offline end-to-end IT run is green. The user runs one real webinar with live STT+LLM and reviews pillola cut quality before the blur work starts.

### Phase 5: blur
- [ ] **T17 Sampler + OCR + cache (M).** Adaptive 2→10 fps on motion, tiled-diff dedup (gap 4), RapidOCR wrapper (Tesseract selectable), `blur/ocr.jsonl` (gap 3). AC: on the fixture, every ground-truth text instance is OCR'd at least once; the analyzed frame count is logged.
- [ ] **T18 Detectors (M).** `detect.py`: regex email/phone/card+Luhn, placeholder regexes for booking/rewards (open question 1); LLM classifier over all of a frame's lines with `keep_visible` + `--presenter`; text and coordinates only; PII never logged (a test asserts the log output has no ground-truth strings). AC: detect coverage ≥80%; with `--no-blur`, zero frames are analyzed and zero LLM calls are made (SPEC-blur criterion 4).
- [ ] **T19 Tracking + manifest + rerun merge (M).** Track linking, pad seconds/pixels, interpolation, merge rule (gap 5). AC: manifest coverage ≥80%; a rerun keeps `manual_*` and disabled entries, and a matching new auto item starts disabled.
- [ ] **T20 Review CLI + report (M).** `blur list/add --text/add --box/remove/restore/report`; `report.html` grouped by pillola, with thumbnail and highlighted box, written only under `work/`. AC: each command changes the manifest as specified; nothing is ever deleted.
- [ ] **T21 Blur apply in render (S).** solid/gaussian/pixelate; render becomes stale on a manifest change. AC: SPEC-blur criterion 3 (remove/add/restore show up in the next render).
- [ ] **T22 Leak check + timing (M).** `blur check` at `motion_fps` over the rendered pillole; ground-truth comparison on the fixture; non-zero exit on a leak; `blur_detect` duration recorded in `state.json`. AC: SPEC-blur criteria 1–2 and project criterion 4 on the fixture, including during the scroll.

**Checkpoint C:** blurred IT pillole from the fixture pass both checks. The user reviews `report.html` on the real webinar.

### Phase 6: dub
- [ ] **T23 Translation (S).** Sentence-by-sentence with the segment as context, glossary-driven UI labels (gap 7). AC: SPEC-dub criterion 4.
- [ ] **T24 TTS Azure (S).** REST + SSML, WAV clips cached per sentence (a resumed run re-synthesizes nothing). AC: contract test; clip duration measured from the file.
- [ ] **T25 TTS ElevenLabs + Gemini (M).** AC: SPEC-dub criterion 3 (same `timeline.json` schema across providers).
- [ ] **T26 Timing planner (S).** Align to the IT start, stretch ≤ `max_stretch`, then freeze, then silence → `dub/timeline.json`. AC: criteria 1–2; timing coverage ≥80%.
- [ ] **T27 Render EN (M).** Audio assembly (decision 2), freeze frames on the output timeline after blur (gap 6), EN metadata. AC: EN pillole render and blur_check passes on them; core criterion 2 (kill during `dub`, rerun resumes at `dub`).

**Checkpoint D (project done):** all 5 project success criteria; the full `pillole run` on a real 60-min webinar produces IT+EN pillole and metadata; blur_detect time is recorded against the ≤ video-duration target on Codespaces 8-core.

## Parallelization
After Checkpoint A: T8–T10 can run in parallel. T14 (fixture) can run in parallel with Phase 2–3. Blur T17–T19 depend only on core + T14, so they can start before Phase 4 ends if a second session is available. Dub depends on segment.

## Risks
| Risk | Impact | Mitigation |
|---|---|---|
| OCR misses text partially cut off at scroll edges, so it isn't blurred but a human can still read it | High | Ground-truth check on the fixture; pad_pixels; the user reviews scroll intervals in the report |
| RapidOCR on CPU is too slow for the ≤ duration target | Med | Tiled dedup, OCR on changed tiles only, measure at T17 |
| Model names and limits in the specs are out of date | Med | Verify against official docs in each provider task; `live` tests |
| Freeze frames in the EN version drift subtitles/metadata timings | Low | A single time map from render, unit-tested |

## Open questions (need answers before the listed task)
0. Blur formats, phone/card and faces: **resolved** 2026-12-02 (see SPEC-blur, "Decisioni").
1. ~~Before T18: PII text to Gemini~~ **Resolved:** allowed under the user's data-processing agreement; Gemini stays the default classifier.
2. **Before T18:** what are the booking and rewards number formats (examples or regex)?
3. **Before T18:** do phone and card stay on by default?
4. **V1 scope:** should faces in participant thumbnails be blurred? The default is no (text only).
5. ~~Before T13: Learning Lab fields~~ **Resolved:** title, description, tags, duration, language and a per-webinar category (`--category`), plus pill number, type, source range and blur flag (SPEC-render).
6. ~~Before T11: segment taxonomy~~ **Resolved:** `intro`, `qa`, `tutorial`, `concetti`, `altro`; only `tutorial` and `concetti` are exported (SPEC-segment).

## Verification (end-to-end)
1. `uv sync && uv run pytest`: offline suite incl. an integration test that generates the fixture video and runs `pillole run` with fake providers, then asserts the outputs, metadata, ground-truth leak check and resume-after-kill.
2. `uv run pytest -m live`: one recorded-cost run per provider (opt-in).
3. Manual: `uv run pillole run input/<real>.mp4 --webinar-id X --presenter "..."`, then `pillole status X`, review `work/X/blur/report.html`, and watch 2 IT + 2 EN pillole.
