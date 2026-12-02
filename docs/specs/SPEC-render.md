# Spec: render

## Objective
Tagliare dal video sorgente le pillole indicate in `segments.json` (solo i segmenti con `pillola` non nullo),
applicare il blur e l'audio della lingua, ed esportare un MP4 per pillola e per lingua più i metadati
`metadata.json` e `metadata.csv` per WH Learning Lab.

## Input
| Artefatto | Uso | Obbligatorio |
|---|---|---|
| video sorgente (`source.json` → `path`) | fotogrammi e audio IT originale (non il FLAC a 16 kHz) | sì |
| `segments.json` | intervalli, titoli, descrizioni, tag | sì |
| `blur/manifest.json` | riquadri da oscurare, solo voci `enabled` | se `blur.enabled` |
| `dub/timeline.json` | clip EN, accelerazioni, freeze frame | per la lingua `en` |

## Taglio
1. Intervallo sorgente della pillola: `start - render.pad_before` → `end + render.pad_after`
   (default 0,2 s e 0,4 s), senza mai entrare nel parlato della frase precedente o successiva
   e senza uscire dal video.
2. Il taglio è al fotogramma: si tengono i fotogrammi con timestamp in [inizio, fine). Niente stream copy,
   che taglierebbe sui keyframe.

## Elaborazione (un solo passaggio per pillola e lingua)
1. ffmpeg decodifica i fotogrammi dell'intervallo a fps costante (gestisce anche i video a frame rate variabile).
2. Blur (se attivo): si applicano i riquadri del manifest attivi in quel momento, interpolati tra i punti
   del `track`, nello stile `blur.style`. Il blur si applica sempre nel tempo **sorgente**.
3. EN: i freeze frame del `dub/timeline.json` ripetono il fotogramma già oscurato; una sola mappa
   tempo sorgente → tempo di uscita serve a video, audio e metadati.
4. I fotogrammi vanno via pipe a ffmpeg: libx264, `render.crf`, `render.preset`, yuv420p, fps del sorgente,
   audio AAC `render.audio_bitrate`, `+faststart`.
5. Audio: IT = traccia originale del sorgente nello stesso intervallo; EN = traccia montata dal modulo dub.
6. Ogni file si scrive su un temporaneo e poi si rinomina: nessun MP4 parziale in `output/`.

## Output: `output/<webinar_id>/`
1. File: `<NN>_<slug>_<lang>.mp4`, con `NN` = numero della pillola su due cifre e `slug` dal `title_it`
   (minuscolo, ASCII, trattini, max 50 caratteri). Lo slug è lo stesso per IT ed EN, così i file restano accoppiati.
2. `metadata.json` e `metadata.csv`, con una riga per pillola e lingua:

| Campo | Origine |
|---|---|
| `webinar_id` | CLI |
| `pillola` | `segments.json` |
| `lang` | `it` / `en` |
| `file` | nome del file MP4 |
| `title` | `title_<lang>` |
| `description` | `description_<lang>` |
| `tags` | `tags_<lang>` (nel CSV separati da `;`) |
| `duration` | durata reale del file, in secondi, con 1 decimale |
| `category` | `--category` del webinar, uguale per tutte le pillole |
| `type` | tipo del segmento (`tutorial` / `concetti`) |
| `source_start`, `source_end` | intervallo nel video sorgente |
| `blur_enabled` | `blur.enabled` |

`--category` si passa a `pillole run` e si conserva in `state.json` come il relatore. Se manca, il campo
resta vuoto e `run` lo segnala con un avviso.

## Comandi
`pillole render <ID>` renderizza tutte le pillole in tutte le lingue configurate. `--pillola N` e
`--lang it|en` limitano il lavoro a una pillola o a una lingua; i metadati vengono comunque riscritti
per tutti i file presenti.

## Success criteria
1. Ogni pillola dura quanto il suo intervallo sorgente (pad inclusi) ±1 fotogramma (IT), o quanto
   la sua timeline (EN).
2. Audio e video di ogni file hanno la stessa durata ±1 fotogramma.
3. `ffprobe` legge ogni file come H.264 yuv420p + AAC, con `moov` in testa (faststart).
4. Una riga di metadati per ogni pillola e lingua; il CSV si apre senza errori; `blur_enabled` rispecchia la config.
5. Un rerun senza modifiche non riscrive nulla; cambiare `render.*`, il manifest o la timeline rifà il render.

## Open Questions
Nessuna.
