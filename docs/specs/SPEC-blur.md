# Spec: blur

## Objective
Oscurare automaticamente i dati personali scritti a schermo, mostrare in un report **tutti** gli elementi oscurati
e permettere di aggiungerne o rimuoverne da CLI prima del render. Attivabile e disattivabile da config, flag o codice.

## Cosa si oscura
| Categoria | Metodo di rilevamento | Default |
|---|---|---|
| `person_name` (nome, cognome) | LLM sul testo OCR del frame | on |
| `email` | regex | on |
| `booking_number` | regex (formato da definire) + LLM | on |
| `rewards_number` (numero utente reward) | regex (formato da definire) + LLM | on |
| `address` | LLM | on |
| `phone` | regex | on (vedi Open Questions) |
| `card_number` | regex + controllo di Luhn | on (vedi Open Questions) |

Restano **visibili** sempre: il nome del relatore (`--presenter` e `blur.keep_visible.names`), la sua miniatura,
i nomi degli hotel e i prezzi.

## Pipeline di rilevamento (`blur detect`)
1. **Campionamento adattivo:** frame a `sample_fps` (2 fps). Dove la differenza tra frame consecutivi supera una soglia
   (scroll, cambio pagina), sale a `motion_fps` (10 fps) per quell'intervallo.
2. **Dedup:** l'OCR gira solo sui frame che cambiano rispetto all'ultimo frame analizzato. Le registrazioni di schermo
   sono per lo più statiche, quindi si analizza una frazione dei frame campionati.
3. **OCR:** RapidOCR restituisce righe di testo con bounding box.
4. **Classificazione:** prima le regex, poi l'LLM su tutte le righe del frame in un'unica chiamata, con l'elenco
   `keep_visible` nel prompt. Si inviano solo testo e coordinate, mai l'immagine.
5. **Tracking:** la stessa stringa in posizioni vicine su frame consecutivi diventa un unico elemento con un intervallo
   temporale. L'intervallo si estende di `pad_seconds` e il riquadro di `pad_pixels`.

## Artefatto: `blur/manifest.json`
```json
{
  "schema_version": 1,
  "items": [
    {
      "id": "B0042",
      "origin": "auto",
      "category": "person_name",
      "text": "Mario Rossi",
      "track": [{"t": 842.5, "box": [120, 340, 400, 380]}, {"t": 843.0, "box": [120, 300, 400, 340]}],
      "start": 842.0, "end": 851.5,
      "enabled": true
    }
  ]
}
```
`origin`: `auto` | `manual_text` | `manual_box`. Il riquadro tra due punti del `track` è interpolato.

## Revisione
1. `blur report` genera `blur/report.html` autonomo, raggruppato per pillola: ID, categoria, testo, intervallo,
   miniatura del frame con il riquadro evidenziato. Il report contiene dati personali: resta in `work/`.
2. `blur remove B0042` imposta `enabled: false`, senza cancellare la voce; `blur restore` la riattiva.
3. `blur add --text "Mario Rossi"` cerca la stringa (match fuzzy) nei risultati OCR già salvati e crea le voci
   corrispondenti, opzionalmente limitate a `--from/--to`.
4. `blur add --box x1,y1,x2,y2 --from T --to T` crea un riquadro fisso.
5. Rieseguire `blur detect` **non sovrascrive** le decisioni manuali: le voci `manual_*` e quelle disattivate a mano
   si conservano, e le nuove voci auto che coincidono con una disattivata nascono disattivate.

## Leak check (`blur check`)
Dopo il render, l'OCR e i rilevatori girano sulle pillole renderizzate a `motion_fps` su tutta la durata.
Ogni PII ancora leggibile finisce in `blur/leakcheck.json` e in cima al report. `run` termina con exit code ≠ 0
se il leak check trova qualcosa.

## Applicazione
L'applicazione al video è a carico del modulo `render`, a partire dal manifest. Stile default `solid`
(riquadro pieno): una pixelatura o una sfocatura leggera sul testo possono essere in parte invertite.

## Success criteria
1. Sul video sintetico: il leak check sulle pillole renderizzate trova 0 dati personali, anche durante lo scroll.
2. Sul video sintetico: nome del relatore, nomi hotel e prezzi non vengono mai oscurati.
3. `remove`, `add`, `restore` si riflettono al render successivo; un nuovo `detect` non annulla le decisioni manuali.
4. Con `blur.enabled: false` o `--no-blur`, nessun frame viene analizzato e nessuna chiamata LLM viene fatta.
5. Sul primo webinar reale, tempo di `blur detect` misurato e registrato in `state.json` (obiettivo indicativo:
   ≤ durata del video su Codespaces 8 core, da validare).

## Open Questions
1. Formato del numero di prenotazione e del numero utente reward (esempi o regex), per i rilevatori deterministici.
2. Telefono e numero di carta non erano nella lista indicata: sono attivi di default. Confermare o disattivare.
3. Le miniature/webcam degli altri partecipanti nell'interfaccia Teams/Zoom (volti, non testo) vanno oscurate?
   La V1 rileva solo testo; i volti richiederebbero face detection aggiuntiva.
