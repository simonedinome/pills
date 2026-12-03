# Spec: core

## Objective
Fornire la struttura comune a tutti i moduli: CLI, configurazione a strati, workspace per webinar,
gestione dello stato degli step con ripresa, registry dei provider. Deve permettere sia l'uso da terminale
sia l'uso come libreria (`from pillole import Pipeline, Settings`).

## Configurazione
Precedenza: flag CLI > variabili d'ambiente `PILLOLE_*` > file YAML (`--config`, default `config.yaml`) > default nel codice.
Segreti (API key) solo da `.env` / variabili d'ambiente, mai nel YAML.

```yaml
languages: [it, en]
providers:
  stt: azure            # azure | elevenlabs | gemini
  tts: gemini           # gemini (azure | elevenlabs: da implementare)
  llm: gemini           # usato da segment, dub/translate, blur/detect
azure:      { region: westeurope, stt_locale: it-IT, tts_voice: en-GB-RyanNeural }
elevenlabs: { stt_model: scribe_v2, tts_model: <da config>, tts_voice_id: <da config> }
gemini:     { stt_model: gemini-3.5-transcribe, tts_model: gemini-3.8-flash-tts, tts_voice: <da config>, llm_model: <da config> }
segment:    { min_seconds: 60, target_max_seconds: 360, hard_max_seconds: 900, include_types: [content] }
blur:
  enabled: true
  categories: [person_name, email, booking_number, rewards_number, address, phone, card_number]
  keep_visible: { names: [], hotel_names: true, prices: true }
  style: solid          # solid | gaussian | pixelate
  sample_fps: 2
  motion_fps: 10
  pad_seconds: 0.5
  pad_pixels: 6
dub:        { max_stretch: 0.15, keep_ui_labels_original: true }
render:     { crf: 23, preset: veryfast, audio_bitrate: 128k }
```
I nomi dei modelli sono solo esempi: vanno verificati al momento dell'implementazione, perché cambiano spesso.

Uso da codice:
```python
settings = Settings.load("config.yaml", overrides={"blur": {"enabled": False}})
Pipeline(settings).run(Path("input/webinar.mp4"), webinar_id="ota-2026-11", presenter="Nome Cognome")
```

## Comandi CLI
```
pillole run <video> --webinar-id ID [--presenter "Nome"] [--no-blur] [--langs it,en] [--from-step STEP] [--force]
pillole status <ID>
pillole stima <video> [--langs it,en] [--blur/--no-blur]   (tempi e costi previsti, nessuna chiamata API)
pillole transcribe <ID>          pillole segment <ID>
pillole blur detect <ID>         pillole blur report <ID>
pillole blur list <ID> [--pillola N]
pillole blur add <ID> --text "Mario Rossi" [--from T --to T]
pillole blur add <ID> --box x1,y1,x2,y2 --from T --to T
pillole blur remove <ID> <BLUR_ID>...       pillole blur restore <ID> <BLUR_ID>...
pillole blur check <ID>          (leak check sulle pillole renderizzate)
pillole dub <ID>                 pillole render <ID> [--pillola N] [--lang it|en]
```
I tempi accettano `mm:ss`, `hh:mm:ss` o secondi.

## Stato e ripresa
`state.json` registra per ogni step: `status` (pending|running|done|failed), hash degli input, versione della config rilevante,
inizio/fine, costo stimato. Uno step si salta se è `done` e gli hash coincidono; `--force` lo rifà.
Se cambia la config di uno step, quello step e tutti i successivi diventano stale.

Grafo degli step: `probe → transcribe → segment → (blur_detect) → (dub) → render`.

## Log del run
Ogni run che esegue almeno uno step scrive in `work/<ID>/logs/`:
1. `<AAAAMMGG-HHMMSS>.log`: tutte le righe con orario; DEBUG di pillole, INFO e oltre delle librerie (una riga
   per chiamata HTTP). Nel terminale le righe delle librerie compaiono solo con `--verbose`.
2. `<stesso nome>.json`: comando, esito (`in corso`, `completato`, `fallito`, `interrotto`, `fermo`) ed errore,
   versioni (pillole, commit git, Python, ffmpeg), macchina, video, impostazioni effettive, stima, e per ogni
   step eseguito stato, orari, durata, costo, uso (secondi di audio, token, chiamate) e dettagli (conteggi).
   Si riscrive dopo ogni step, quindi un run interrotto lascia comunque un riepilogo leggibile.

Nessuno dei due contiene testo della trascrizione o testo letto a schermo: solo conteggi e categorie.

## Stima di tempi e costi
Per ogni step: tempo = parte fissa + ritmo × unità; uso delle API = ritmo × unità; costo = uso × `prezzi:` in config
(USD). Unità: minuti di video (transcribe, segment, blur_detect), minuti di pillole (dub; prima della segmentazione
il 60% del video), minuti di output = pillole × lingue (render, blur_check). I ritmi di partenza sono misurati su
4 core; ogni step completato aggiunge tempo e uso reali a `work/stime.json` e la stima moltiplica quella di partenza
per la mediana di reale ÷ partenza sugli ultimi 10 run con gli stessi provider e modelli. Un run stampa la stima all'avvio e il confronto "stima → reale" alla fine.

## Avanzamento
Su un terminale interattivo: una barra per il run (step k/n, trascorso, rimanente) e una per lo step in corso.
Con output su file (`nohup … > run.log`): una riga ogni 30 s con step, avanzamento e tempo rimanente.
Il rimanente è trascorso / fatto × da fare dentro lo step, più la stima degli step successivi; gli step senza
avanzamento misurabile (una sola chiamata API) avanzano rispetto alla loro stima.

## Success criteria
1. Ogni valore di config è sovrascrivibile da flag ed env; un test copre la precedenza.
2. Un `run` interrotto con kill durante `dub` riparte da `dub` con `pillole run ... ` senza rifare transcribe/segment.
3. Gli artefatti non sono mai lasciati scritti a metà (scrittura atomica).
4. `pillole status` mostra lo stato di ogni step, la durata e il costo stimato.
5. Ogni run lascia un log testuale e un riepilogo JSON; un run interrotto o fallito lo dichiara nel riepilogo.

## Open Questions
Nessuna.
