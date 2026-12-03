# Spec: transcribe

## Objective
Estrarre l'audio dal video e produrre una trascrizione italiana con timestamp a parola,
normalizzata in un unico formato indipendente dal provider.

## Pipeline
1. `ffmpeg` estrae l'audio come FLAC mono 16 kHz (`work/<id>/audio.flac`).
2. Il provider configurato trascrive con lingua `it`.
3. `normalize` converte la risposta nel formato comune e costruisce le frasi dalla punteggiatura,
   spezzando anche sulle pause > 0,8 s, ma solo se entrambi i pezzi durano almeno 1,5 s: i frammenti
   più corti (es. «e» isolata da un'esitazione) si uniscono alla frase vicina. Una frase oltre 30 s
   si spezza sulla pausa più lunga al suo interno.

## Provider
| Provider | Endpoint | Vincoli noti | Note |
|---|---|---|---|
| `azure` | Fast transcription API, timestamp a parola | file < 2 h e < 300 MB | default; dati in UE scegliendo la region |
| `elevenlabs` | Speech-to-Text, modello Scribe v2 | — | `timestamps_granularity=word` |
| `gemini` | `gemini-3.5-transcribe`, timestamp a parola | timestamp a parola in preview; su Vertex documentati limite 15 min per file e calo di accuratezza con i timestamp | audio a chunk da 10 min con 5 s di overlap, deduplica sull'overlap |

Vincoli da riverificare in implementazione contro la documentazione ufficiale.

## Artefatto: `transcript.json`
```json
{
  "schema_version": 1,
  "provider": "azure",
  "language": "it",
  "duration": 3612.4,
  "words": [{"id": 0, "text": "Buongiorno", "start": 1.20, "end": 1.74}],
  "sentences": [{"id": 0, "text": "Buongiorno a tutti.", "start": 1.20, "end": 2.31, "word_ids": [0, 1, 2]}]
}
```

## Success criteria
1. Per ogni provider, il contract test sulla risposta registrata produce un `transcript.json` valido.
2. Le parole sono in ordine cronologico, senza sovrapposizioni, e ogni frase copre le sue parole.
3. Con Gemini, l'unione dei chunk non duplica né perde parole nell'overlap (test sulla fixture).
4. Le chiamate fallite vengono ritentate fino a 3 volte con backoff; dopo, lo step va in `failed` con un messaggio chiaro.

## Open Questions
Nessuna.
