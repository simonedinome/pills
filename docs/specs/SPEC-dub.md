# Spec: dub

## Objective
Produrre la traccia audio inglese di ogni pillola, sincronizzata con quello che succede a schermo,
sostituendo integralmente la voce italiana (niente lip-sync).

## Pipeline
1. **Traduzione:** l'LLM traduce frase per frase con l'intero segmento come contesto. Le etichette dell'interfaccia
   visibili a schermo restano in italiano tra virgolette, con la traduzione tra parentesi la prima volta:
   «click "Prenotazioni" (Bookings)». Disattivabile con `dub.keep_ui_labels_original: false`.
2. **Sintesi:** TTS per frase con il provider configurato (`azure` | `elevenlabs` | `gemini`), voce da config.
3. **Timing:** ogni frase EN si allinea all'inizio della frase IT corrispondente.
   1. Se è più lunga dello spazio disponibile (fino all'inizio della frase successiva), si accelera fino a `max_stretch` (+15%).
   2. Se non basta, si allunga il video con un fermo immagine (freeze frame) alla fine della frase IT.
   3. Se è più corta, si lascia silenzio.
4. Il risultato è un piano di montaggio che `render` applica.

## Artefatto: `dub/timeline.json`
```json
{
  "schema_version": 1,
  "segment_id": 3,
  "items": [
    {"sentence_id": 112, "src_start": 842.10, "src_end": 846.80,
     "text_en": "Now open the \"Tariffe\" (Rates) menu.",
     "clip": "dub/clips/s3_112.wav", "clip_duration": 5.2,
     "stretch": 1.10, "freeze_after": 0.0}
  ]
}
```

## Success criteria
1. Ogni frase EN inizia entro 0,3 s dall'inizio della frase IT corrispondente, al netto dei freeze frame precedenti.
2. Nessuna frase accelerata oltre `max_stretch`.
3. Il cambio di provider TTS da config produce lo stesso schema di `timeline.json`.
4. Le etichette UI di un glossario di test restano in italiano nel testo EN.

## Open Questions
Nessuna.
