# Capability Map: webinar-pillole

Tool CLI (usabile anche come libreria Python) che trasforma un webinar Teams/Zoom registrato in italiano
(schermo condiviso + voce del relatore) in **pillole tagliate per argomento**, in versione **IT** e **EN doppiata**,
con **blur dei dati personali** revisionabile e **metadati** pronti per WH Learning Lab (V1) e Agentforce (V2).

Stato: BOZZA — in attesa di approvazione.

## Moduli

| Module id | Responsabilità | Dipende da |
|---|---|---|
| `core` | CLI, config a strati, workspace per webinar, stato step e ripresa, provider registry | — |
| `transcribe` | Audio → trascrizione IT normalizzata con timestamp a parola e frasi | core |
| `segment` | Trascrizione → pillole per argomento + titoli/descrizioni/tag IT e EN | transcribe |
| `blur` | OCR frame, rilevamento PII, manifest, report HTML, add/remove/list, leak check | core |
| `dub` | Traduzione IT→EN per frase, TTS, piano di sincronizzazione | transcribe, segment |
| `render` | Taglio, applicazione blur, mux audio, export MP4 + metadati JSON/CSV | segment; blur e dub opzionali |

Ordine di build: `core` → `transcribe` → `segment` → `render` (prima pillola IT end-to-end, senza blur) → `blur` → `dub`.

Il contratto tra moduli è costituito dagli artefatti JSON nel workspace; ogni schema è definito nella spec del modulo che lo produce.

```
transcribe ──transcript.json──▶ segment ──segments.json──▶ dub ──dub/timeline.json──┐
     │                                       │                                      ▼
     └──────────────────────────────────────────────────────────────────────────▶ render ──▶ output/
blur ──blur/manifest.json───────────────────────────────────────────────────────────┘
```

---

## Decisioni trasversali (valgono per tutti i moduli)

### Tech stack
1. Python 3.12, gestione dipendenze con `uv`.
2. CLI: Typer. Config: pydantic-settings (YAML + env + flag). Modelli dati: pydantic v2.
3. Video: ffmpeg/ffprobe (binari di sistema) + PyAV/OpenCV per l'elaborazione frame del blur.
4. OCR: RapidOCR (modelli PaddleOCR su ONNX Runtime, CPU) come default; Tesseract come alternativa da config.
5. Provider esterni intercambiabili da config: Azure AI Speech, ElevenLabs, Gemini (STT e TTS); LLM per segmentazione, traduzione e classificazione PII: Gemini di default, modello da config.
6. Ambiente di esecuzione: GitHub Codespaces (CPU, niente GPU). Macchina consigliata: 8 core.

### Comandi
```
uv sync                                   # installa dipendenze
uv run pillole run input/webinar.mp4 --webinar-id ota-2026-11 --presenter "Nome Cognome"
uv run pillole status ota-2026-11
uv run pytest                             # test offline (default)
uv run pytest -m live                     # test contro API reali (opt-in, costa)
uv run ruff check --fix . && uv run ruff format .
uv run mypy src
```

### Struttura progetto
```
src/pillole/
  core/          config, workspace, state, provider registry, logging
  transcribe/    providers/{azure,elevenlabs,gemini}.py, normalize.py
  segment/       segmenter.py, validate.py, prompts/
  blur/          sampler.py, ocr.py, detect.py, manifest.py, report.py, leakcheck.py
  dub/           translate.py, providers/{azure,elevenlabs,gemini}.py, timing.py
  render/        cut.py, blur_apply.py, mux.py, export.py
  cli.py
tests/
  fixtures/      video sintetici, risposte provider registrate
  unit/ integration/ live/
scripts/make_fixture_video.py
config.example.yaml
work/            artefatti intermedi per webinar (gitignored)
output/          pillole finali (gitignored)
input/           video sorgente (gitignored)
```

### Workspace per webinar
```
work/<webinar_id>/
  state.json            stato step, hash input, timestamp, costi
  source.json           probe del video (durata, fps, risoluzione)
  audio.flac
  transcript.json
  segments.json
  blur/manifest.json  blur/frames/  blur/report.html  blur/leakcheck.json
  dub/timeline.json   dub/clips/*.wav
```

### Code style
```python
class Transcriber(Protocol):
    name: str
    def transcribe(self, audio: Path, language: str) -> Transcript: ...

@register_transcriber("azure")
class AzureTranscriber:
    name = "azure"

    def __init__(self, settings: AzureSettings) -> None:
        self._settings = settings

    def transcribe(self, audio: Path, language: str) -> Transcript:
        raw = self._post_fast_transcription(audio, language)
        return normalize_azure(raw)
```
Convenzioni: identificatori e docstring in inglese, messaggi CLI in italiano; type hints ovunque;
niente logica di business nella CLI (la CLI chiama `Pipeline`); ogni scrittura di artefatto è atomica
(scrittura su file temporaneo + rename); ogni artefatto JSON ha `schema_version`.

### Testing strategy
1. pytest; test offline di default, i test contro API reali sono marcati `live` e opt-in.
2. Provider testati con risposte registrate (fixture JSON) → contract test sul formato normalizzato.
3. Video sintetico generato da `scripts/make_fixture_video.py`: finto gestionale con tabella di ospiti, email,
   numeri prenotazione, scroll, nome relatore, nomi hotel e prezzi. È il banco di prova del blur.
4. Copertura ≥80% su `core`, `segment/validate`, `blur/manifest`, `blur/detect`, `dub/timing`.

### Boundaries
**Always:** eseguire `pytest` prima di ogni commit; mantenere le decisioni manuali sul blur attraverso i rerun;
registrare durata e costo stimato per step in `state.json`; tagliare solo su confini di frase.

**Ask first:** nuove dipendenze oltre a quelle elencate; modifiche agli schemi JSON (bump `schema_version`);
modifiche alle categorie PII di default; invio del **video** (non solo audio/testo) a un servizio esterno.

**Never:** committare `.env`, `work/`, `output/`, `input/` o qualunque video; scrivere testo PII rilevato nei log
(solo nel manifest dentro `work/`); cancellare voci del manifest create o modificate a mano; pubblicare il report HTML.

### Success criteria di progetto
1. `pillole run` su un webinar reale di 60 min produce pillole IT ed EN in `output/<webinar_id>/`, ognuna tra 60 s e 900 s,
   più `metadata.json` e `metadata.csv`.
2. Un run interrotto riprende dallo step fallito senza rifare quelli completati.
3. Cambiare provider STT/TTS/LLM richiede solo una modifica a config o flag.
4. Sul video sintetico il leak check non trova nessun dato personale residuo nelle pillole renderizzate, e il nome del relatore,
   i nomi degli hotel e i prezzi restano visibili.
5. `--no-blur` (o `blur.enabled: false`) salta rilevamento e applicazione, e i metadati riportano `blur_enabled: false`.

### Out of scope (V1)
Integrazione Agentforce, upload automatico su WH Learning Lab, UI web, lip-sync, video con relatore a tutto schermo,
lingue diverse da IT/EN, voce clonata del relatore, sottotitoli.
