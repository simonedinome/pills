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
