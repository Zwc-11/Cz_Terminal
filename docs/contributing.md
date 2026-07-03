# Contributing

## Development Setup
- Python 3.11+
- Node 18+

Backend:
```bash
python -m venv .venv
pip install -e backend/py[dev]
```

Frontend:
```bash
cd frontend
npm install
```

## Style Guide
- Python: `ruff` + `black` (line length 100)
- Frontend: `eslint` + `prettier`
- Keep API responses wrapped in the `ApiResponse` envelope.
- Frontend should call the backend only via `frontend/src/api/client.ts`.

## Testing
```bash
python -m pytest backend/py/tests
python -m pytest MLtraining/ms_sop21_logit_binance/tests -q
cd frontend && npm run test:e2e
```

Repo health:
```bash
python tools/dev/repo_health_check.py
```

## Pull Requests
- Keep changes scoped and documented.
- Update docs when behavior or APIs change.
- Add tests for parsing, optimization streaming, or engine behavior when relevant.
- Keep generated outputs (`Backtesting/results`, `MLtraining/**/runs`) out of commits.
