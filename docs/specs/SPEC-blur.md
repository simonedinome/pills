# Spec: blur

## Objective
Oscurare automaticamente i dati personali scritti a schermo, mostrare in un report **tutti** gli elementi oscurati
e permettere di aggiungerne o rimuoverne da CLI prima del render. Attivabile e disattivabile da config, flag o codice.

## Cosa si oscura
| Categoria | Metodo di rilevamento | Default |
|---|---|---|
| `person_name` (nome, cognome) | LLM sul testo OCR del frame | on |
| `email` | regex | on |
| `booking_number` | regex: `1-2026-88363335801` (`\d-\d{4}-\d{11}`) oppure qualunque sequenza nuda di 9–11 cifre, sempre | on |
| `rewards_number` (member id del programma reward) | regex: 16 cifre, anche a gruppi di 4 separati da spazio o trattino (es. `6006637805278959`) | on |
| `address` | LLM | on |
| `phone` | regex | on |
| `card_number` | regex 13–19 cifre + controllo di Luhn; un numero di 16 cifre è una carta solo se la riga dice «carta», «card», «visa»… (altrimenti è un member id: i member id possono superare Luhn) | on |

Restano **visibili** sempre: il nome del relatore (`--presenter` e `blur.keep_visible.names`), la sua miniatura,
i nomi degli hotel e i prezzi.

## Pipeline di rilevamento (`blur detect`)
1. **Campionamento adattivo:** frame a `sample_fps` (2 fps). Dove la differenza tra frame consecutivi supera una soglia
   (scroll, cambio pagina), sale a `motion_fps` (10 fps) per quell'intervallo.
2. **Dedup:** l'OCR gira solo sui frame che cambiano rispetto all'ultimo frame analizzato, confrontando una griglia
   16×9 di riquadri su una miniatura in scala di grigi (basta un riquadro cambiato, es. un tooltip). Le registrazioni
   di schermo sono per lo più statiche, quindi si analizza una frazione dei frame campionati.
3. **OCR:** RapidOCR restituisce righe di testo con bounding box. I risultati si salvano in `blur/ocr.jsonl`
   (una riga per frame analizzato), che `blur add --text` usa per cercare le stringhe.
4. **Classificazione:** prima le regex, poi l'LLM sulle righe di testo **distinte** del webinar, a gruppi di circa 150
   per chiamata, con l'elenco `keep_visible` nel prompt; ogni riga si classifica una volta sola e il risultato si
   conserva in `blur/classify_cache.json`. Si inviano solo testo, mai l'immagine. (Una chiamata per frame
   costerebbe centinaia di chiamate per webinar.)
5. **Tracking:** la stessa stringa in posizioni vicine su frame consecutivi diventa un unico elemento con un intervallo
   temporale. L'intervallo si estende di `pad_seconds` e il riquadro di `pad_pixels`; l'estensione non supera mai
   i frame analizzati vicini, dove lo schermo è cambiato (altrimenti il riquadro coprirebbe per mezzo secondo
   la schermata precedente o successiva, compresi hotel e prezzi).

## Artefatto: `blur/manifest.json`
```json
{
  "schema_version": 1,
  "next_id": 43,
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
`next_id` è il prossimo ID da assegnare: gli ID non vengono mai riusati, nemmeno dopo un nuovo `detect`.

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
Dopo il render, l'OCR e i rilevatori girano sulle pillole renderizzate a `motion_fps` su tutta la durata,
con la stessa deduplica del rilevamento (frame identici danno lo stesso OCR).
Ogni PII ancora leggibile finisce in `blur/leakcheck.json` e in cima al report. `run` termina con exit code ≠ 0
se il leak check trova qualcosa.

## Applicazione
L'applicazione al video è a carico del modulo `render`, a partire dal manifest. Stile default `solid`
(riquadro pieno): una pixelatura o una sfocatura leggera sul testo possono essere in parte invertite.

## Success criteria
1. Sul video sintetico: il leak check sulle pillole renderizzate trova 0 dati personali, anche durante lo scroll.
2. Sul video sintetico: nome del relatore, nomi hotel e prezzi non vengono mai oscurati, salvo al massimo un frame
   (1/`motion_fps`) a ridosso di un cambio di schermata: il riquadro parte con un passo di anticipo per non lasciar
   trapelare il primo frame di un popup.
3. `remove`, `add`, `restore` si riflettono al render successivo; un nuovo `detect` non annulla le decisioni manuali.
4. Con `blur.enabled: false` o `--no-blur`, nessun frame viene analizzato e nessuna chiamata LLM viene fatta.
5. Sul primo webinar reale, tempo di `blur detect` misurato e registrato in `state.json` (obiettivo indicativo:
   ≤ durata del video su Codespaces 8 core, da validare).

## Decisioni (ex Open Questions, risolte il 2026-12-02)
1. Prenotazione: `1-2026-88363335801`, oppure solo cifre (`88363335801`, `883633358`); ogni sequenza nuda di
   9–11 cifre si oscura sempre. Numero reward = member id a 16 cifre (es. `6006637805278959`).
2. Telefono e carta: oscurati di default.
3. Volti e miniature dei partecipanti: fuori dalla V1 (solo testo).
