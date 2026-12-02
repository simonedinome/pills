# Todo: webinar-pillole

Details, acceptance criteria and rationale: `tasks/plan.md`.


## Phase 0: Bootstrap
- [x] T1 Project skeleton (S)

## Phase 1: core
- [x] T2 Settings (M)
- [x] T3 Workspace + artifacts (M)
- [x] T4 State + step DAG (M)
- [x] T5 Provider registry + fakes + retry (M)
- [x] T6 CLI + Pipeline + status (M)

- [x] Checkpoint A

## Phase 2: transcribe
- [x] T7 Audio + transcript model + normalize (M)
- [x] T8 Azure STT (S)
- [x] T9 ElevenLabs STT (S)
- [x] T10 Gemini STT with chunking (M)

## Phase 3: segment
- [x] T11 Write SPEC-segment (S, user approval required)
- [x] T12 Segmenter + validate/repair (M)

## Phase 4: first IT pillola end-to-end (milestone in the map)
- [x] T13 Write SPEC-render (S, user approval required)
- [x] T14 Synthetic fixture video (M)
- [x] T15 Render IT without blur (M)
- [x] T16 Export + pipeline wiring (S)

- [x] Checkpoint B

## Phase 5: blur
- [x] T17 Sampler + OCR + cache (M)
- [x] T18 Detectors (M)
- [x] T19 Tracking + manifest + rerun merge (M)
- [x] T20 Review CLI + report (M)
- [x] T21 Blur apply in render (S)
- [x] T22 Leak check + timing (M)

- [ ] Checkpoint C

## Phase 6: dub
- [ ] T23 Translation (S)
- [ ] T24 TTS Azure (S)
- [ ] T25 TTS ElevenLabs + Gemini (M)
- [ ] T26 Timing planner (S)
- [ ] T27 Render EN (M)

- [ ] Checkpoint D (project done)
