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
- [ ] T11 Write SPEC-segment (S, user approval required)
- [ ] T12 Segmenter + validate/repair (M)

## Phase 4: first IT pillola end-to-end (milestone in the map)
- [ ] T13 Write SPEC-render (S, user approval required)
- [ ] T14 Synthetic fixture video (M)
- [ ] T15 Render IT without blur (M)
- [ ] T16 Export + pipeline wiring (S)

- [ ] Checkpoint B

## Phase 5: blur
- [ ] T17 Sampler + OCR + cache (M)
- [ ] T18 Detectors (M)
- [ ] T19 Tracking + manifest + rerun merge (M)
- [ ] T20 Review CLI + report (M)
- [ ] T21 Blur apply in render (S)
- [ ] T22 Leak check + timing (M)

- [ ] Checkpoint C

## Phase 6: dub
- [ ] T23 Translation (S)
- [ ] T24 TTS Azure (S)
- [ ] T25 TTS ElevenLabs + Gemini (M)
- [ ] T26 Timing planner (S)
- [ ] T27 Render EN (M)

- [ ] Checkpoint D (project done)
