# Engineering Standards

These are the baseline standards for production-grade contributions in this repo.

## 1) Change Scope
- Keep each PR/task scoped to one functional area when possible.
- Separate refactor, feature, and data/output changes.
- Avoid mixing generated artifacts with source edits.

## 2) Code Quality Gate
- Python:
  - Compile check for touched modules.
  - Unit tests for touched behavior.
  - Keep functions cohesive and typed where practical.
- Frontend:
  - `npm run lint` must pass.
  - Keep API calls centralized in `frontend/src/api/client.ts`.

## 3) Runtime Safety
- Prefer paper/simulated trading by default.
- For exchange integrations:
  - Explicit transport mode (`ws`/`rest`).
  - Log every decision and trade event.
  - Include timestamps and reasons for auditability.

## 4) Reproducibility
- Deterministic seeds for research/backtesting runs where applicable.
- Persist run configuration and summary under run folder.
- Keep command-line entry points stable and documented.

## 5) Folder Hygiene
- Source stays in owning module folders.
- Generated logs/results/models stay in ignored output folders.
- Every major module should have:
  - `README.md`
  - explicit run command(s)
  - test entry point

## 6) CI Expectations
- CI should cover at least:
  - backend lint + tests
  - frontend lint + tests
  - ML module tests/compile checks
  - repo health checks

## 7) Documentation Rule
- Any behavior change must update one of:
  - module README
  - `docs/` reference page
  - API contract docs (if request/response changed)
