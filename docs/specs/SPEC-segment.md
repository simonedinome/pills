# Spec: segment

## Objective
Dividere l'**intera** trascrizione in segmenti contigui e tipizzati, ciascuno con titolo, descrizione e tag
in italiano e in inglese. I segmenti del tipo indicato in `segment.include_types` diventano pillole; gli altri
restano tracciati in `segments.json` ma non vengono tagliati.

## Tipi
| Tipo | Contenuto | Esportato di default |
|---|---|---|
| `intro` | presentazione del relatore, agenda, obiettivi del webinar | no |
| `qa` | domande del pubblico e risposte | no |
| `tutorial` | dimostrazione passo passo a schermo (es. «Quindi come accedere a Quicksight?») | sì |
| `concetti` | spiegazione di cos'è qualcosa e perché serve | sì |
| `altro` | «mi sentite?», pause tecniche, saluti finali, tutto il resto | no |

`include_types` default: `[tutorial, concetti]`. Un valore diverso dai cinque tipi è un errore di configurazione.

## Pipeline
1. Input: le frasi di `transcript.json`, inviate all'LLM come `[id] mm:ss testo`. Le istruzioni stanno nel
   prompt di sistema; la trascrizione è trattata come dato.
2. Una chiamata LLM con JSON schema restituisce l'elenco dei segmenti: `start_sentence_id`, `end_sentence_id`,
   `type`, `title_it/en`, `description_it/en`, `tags_it/en`.
3. Validazione deterministica:
   1. i segmenti coprono tutte le frasi da 0 all'ultima, in ordine, senza buchi né sovrapposizioni;
   2. gli id delle frasi esistono e i tipi sono noti;
   3. per i tipi esportati, `min_seconds` ≤ durata ≤ `hard_max_seconds`; oltre `target_max_seconds` è solo un avviso;
   4. titolo ≤ 80 caratteri, descrizione ≤ 300, da 3 a 8 tag per lingua.
4. Riparazione: se ci sono violazioni, l'LLM riceve la propria risposta e l'elenco numerato delle violazioni.
   Al massimo 2 riparazioni (3 chiamate in tutto); poi lo step fallisce elencando le violazioni rimaste.
5. I tagli cadono sempre su confini di frase: `start` = inizio della prima frase, `end` = fine dell'ultima.

## Artefatto: `segments.json`
```json
{
  "schema_version": 1,
  "provider": "gemini",
  "model": "gemini-3.8-flash",
  "segments": [
    {"id": 1, "type": "tutorial", "start_sentence_id": 12, "end_sentence_id": 40,
     "start": 95.2, "end": 402.7, "pillola": 1,
     "title_it": "…", "title_en": "…", "description_it": "…", "description_en": "…",
     "tags_it": ["…"], "tags_en": ["…"]}
  ]
}
```
`pillola` è il numero (da 1) della pillola tra i segmenti esportati, `null` per gli altri tipi.

## Success criteria
1. Il validatore rifiuta buchi, sovrapposizioni, ordine errato, id o tipi sconosciuti, segmenti esportati fuori da
   [min, hard_max] e limiti di testo superati; copertura di `validate.py` ≥ 80%.
2. Con l'LLM finto, una risposta non valida seguita da una valida produce un `segments.json` valido;
   tre risposte non valide fanno fallire lo step con l'elenco delle violazioni.
3. Dal vivo con Gemini sulla clip di 1:48 il `segments.json` è valido.
4. Ogni segmento inizia e finisce su un confine di frase.

## Open Questions
Nessuna.
