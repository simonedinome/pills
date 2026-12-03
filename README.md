# pillole

Turns a recorded Teams/Zoom webinar in Italian into topic-based video pills in Italian and dubbed English,
with reviewable blurring of on-screen personal data.

Specs: `docs/specs/`. Plan and progress: `tasks/plan.md`, `tasks/todo.md`.

```
uv sync
uv run pillole run input/webinar.mp4 --webinar-id ota-2026-11 --presenter "Nome Cognome"
uv run pillole status ota-2026-11
uv run pytest
```

## Provarlo su GitHub Codespaces

Il repository contiene una configurazione `.devcontainer/`: il Codespace si prepara da solo
(ffmpeg, uv, dipendenze, cartella `input/`, `config.yaml` con Gemini per trascrizione,
segmentazione e blur).

1. **Salva la chiave Gemini come secret di Codespaces.** Su GitHub: foto profilo → *Settings* →
   *Codespaces* → *Secrets* → *New secret*. Nome `PILLOLE_GEMINI_API_KEY`, valore la chiave di
   Google AI Studio, accesso al repository `simonedinome/pills`. La chiave non va mai in un file.
2. **Crea il Codespace.** Nel repository: *Code* → *Codespaces* → *…* → *New with options*.
   Scegli il branch (`claude/admiring-mendel-jpe1ol` finché la PR non è unita) e il tipo di
   macchina **8-core**: è quella su cui si misurano i tempi del blur. Il primo avvio richiede
   qualche minuto per l'installazione.
3. **Carica il video**: trascinalo nella cartella `input/` nel pannello dei file.
4. **Lancia la pipeline** nel terminale. Su un webinar lungo il blur richiede decine di minuti:
   lancialo in modo che continui anche se chiudi il terminale, con il log in `run.log`
   (il nome del file va tra virgolette se contiene spazi).

   ```bash
   nohup uv run pillole run "input/webinar.mp4" --webinar-id test-1 --langs it --presenter "Nome Cognome" --category "Revenue Management" > run.log 2>&1 &
   ```

   Segui l'avanzamento (Ctrl+C chiude solo la visualizzazione): ogni 30 secondi il blur scrive
   a che punto è e quanto manca.

   ```bash
   tail -f run.log
   ```

   Per avere anche la versione inglese doppiata usa `--langs it,en`; con `--no-blur` salti il blur
   (utile finché non serve).
   Codespaces si ferma dopo 30 minuti senza tua attività e interrompe anche i comandi: alza il
   limite in GitHub → *Settings* → *Codespaces* → *Default idle timeout* (fino a 240 minuti).
   Se il run si interrompe, rilancia lo stesso comando: riparte dallo step in cui si era fermato
   e, dentro il blur, dal punto del video già analizzato.
5. **Controlla lo stato e i tempi** (il blur è `blur_detect` + `blur_check`):

   ```bash
   uv run pillole status test-1
   ```

6. **Rivedi il blur**: `uv run pillole blur list test-1`, poi apri il report.

   ```bash
   uv run pillole blur report test-1
   ```

   Il file è `work/test-1/blur/report.html`: tasto destro → *Download* e aprilo nel browser.
   Per correggere: `uv run pillole blur remove test-1 B0003`, `uv run pillole blur add test-1
   --text "Mario Rossi"`, poi `uv run pillole render test-1` e `uv run pillole blur check test-1`.
7. **Le pillole** sono in `output/test-1/`, con `metadata.json` e `metadata.csv`.
8. **Scegli la voce inglese**: questo comando legge le prime frasi del doppiaggio con 6 voci diverse e
   salva un file per voce in `output/test-1/voci/` (scaricali e ascoltali).

   ```bash
   uv run pillole voci test-1
   ```

   Poi scrivi la voce scelta in `config.yaml`, per esempio `gemini: {tts_voice: Charon}`, e rilancia
   `pillole run`: rifà solo il doppiaggio e le pillole inglesi.
9. **Nomi dei file**: se hai pillole create prima di dicembre 2026 con il nome troncato a metà parola,
   `uv run pillole render test-1 --force` le rigenera con il nome nuovo e cancella quelle vecchie.

Il report e i video contengono dati personali: restano nelle cartelle `work/`, `input/` e
`output/`, escluse da git. Non committarli e non condividerli.
